import copy
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from jsonschema import Draft202012Validator, ValidationError

from tools.hardware_catalog import (
    CATALOG_ROOT,
    check_history,
    legacy_exports,
    load_devices,
    query_catalog,
    read_json,
    validate_device,
    validate_query_report,
)


class DeviceCatalogTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.devices = load_devices(check_files=False)
        cls.schema = read_json(CATALOG_ROOT / "catalog.schema.json")
        cls.cli = (
            Path(os.environ["TEST_SRCDIR"])
            / os.environ["TEST_WORKSPACE"]
            / "tools/hardware_catalog_cli"
        )

    def camera(self):
        return copy.deepcopy(self.devices["sunplus-spca2281-xwf-1080p"])

    def test_one_file_contains_all_existing_history_and_inline_evidence(self):
        self.assertEqual(len(self.devices), 14)
        tests = [t for d in self.devices.values() for t in d["validation_history"]]
        self.assertEqual(len(tests), 13)
        self.assertEqual(sum(t["result"] == "failed" for t in tests), 4)
        self.assertEqual(sum(d["kind"] == "software" for d in self.devices.values()), 5)
        self.assertEqual(
            sum(
                d["integration"]["status"] == "integrated"
                for d in self.devices.values()
            ),
            13,
        )
        software = [d for d in self.devices.values() if d["kind"] == "software"]
        self.assertEqual(
            sum(d["integration"]["status"] == "integrated" for d in software), 5
        )
        for device in software:
            self.assertEqual(device["validation_history"], [])
            self.assertEqual(device["support_history"], [])

        self.assertEqual(
            self.devices["arduino-uno"]["integration"]["status"], "unsupported"
        )
        for test in tests:
            self.assertIsNone(test["executed_by"])
            self.assertIsNone(test["validated_by"])
            self.assertIn("setup", test)
            self.assertIn("specification", test)
            for e in test["evidence"]:
                self.assertEqual(e["availability"], "inline")
                self.assertEqual(
                    hashlib.sha256(e["notes"].encode()).hexdigest(), e["sha256"]
                )

    def qualified_fixture(self):
        device = self.camera()
        device["integration"]["status"] = "integrated"
        device["integration"].pop("legacy_attestation", None)
        run = copy.deepcopy(device["validation_history"][0])
        run.update(
            id="synthetic-qualification",
            date="2026-01-01",
            date_timezone="UTC",
            started_at="2026-01-01T00:00:00Z",
            completed_at="2026-01-01T00:01:00Z",
            executed_by=dict(
                provider="github", username="fixture-operator", organization=None
            ),
            validated_by=dict(
                provider="github", username="fixture-reviewer", organization=None
            ),
            validated_at="2026-01-01T00:02:00Z",
            review_reference="https://example.invalid/review",
            review_status="reviewed",
            validation_context="joshua_hardware",
            provenance="complete",
        )
        run["setup"]["configuration"][0]["sha256"] = "a" * 64
        review = dict(
            id="synthetic-support",
            capabilities=["image-capture"],
            run_ids=[run["id"]],
            status="supported",
            scope="Synthetic fixture only",
            validated_at="2026-01-01T00:03:00Z",
            validated_by=run["validated_by"],
            review_reference=run["review_reference"],
            limitations=["Fixture only; no real test"],
            supersedes=None,
        )
        device["validation_history"].append(run)
        device["support_history"].append(review)
        return device, run, review

    def test_legacy_attestation_is_scoped_to_existing_hardware(self):
        d = self.camera()
        validate_device(d, check_files=False)
        d["id"] = "new-camera"
        d["validation_history"] = []
        d["support_history"] = []
        d.pop("compatibility", None)
        with self.assertRaisesRegex(ValueError, "Integrated"):
            validate_device(d, check_files=False)
        d = self.camera()
        d["integration"]["legacy_attestation"]["capabilities"] = ["unrelated"]
        with self.assertRaisesRegex(ValueError, "Integrated"):
            validate_device(d, check_files=False)

    def test_legacy_attestation_cannot_override_regression(self):
        d = self.camera()
        regression = copy.deepcopy(d["support_history"][0])
        regression.update(
            id="regression",
            status="regression",
            validated_by=dict(
                provider="github", username="fixture-reviewer", organization=None
            ),
            validated_at="2026-12-26T00:00:00Z",
            review_reference="https://example.invalid/review",
        )
        d["support_history"].append(regression)
        with self.assertRaisesRegex(ValueError, "Integrated"):
            validate_device(d, check_files=False)
        d["integration"]["status"] = "candidate"
        validate_device(d, check_files=False)

    def test_software_legacy_attestation_is_exact_and_closed(self):
        for ident in (
            "alsa-project-alsa-lib",
            "opencv-opencv",
            "openethercatsociety-soem",
            "openethercatsociety-soes",
            "pybricks-pybricksdev",
        ):
            with self.subTest(ident=ident):
                device = copy.deepcopy(self.devices[ident])
                Draft202012Validator(self.schema).validate(device)
                validate_device(device, check_files=False)
                self.assertTrue(device["integration"]["implemented"])
                self.assertEqual(
                    device["integration"]["legacy_attestation"]["reference"],
                    "https://github.com/joshuarobotics/Joshua/pull/214",
                )

        original = self.devices["alsa-project-alsa-lib"]
        for mutation in (
            "identity",
            "scope",
            "reference",
            "no_attestation",
            "missing_source",
            "hardware_attestation",
        ):
            with self.subTest(mutation=mutation):
                device = copy.deepcopy(original)
                if mutation == "identity":
                    device["id"] = "new-software"
                elif mutation == "scope":
                    device["integration"]["legacy_attestation"]["capabilities"] = [
                        "new-scope"
                    ]
                elif mutation == "reference":
                    device["integration"]["legacy_attestation"][
                        "reference"
                    ] = "https://github.com/joshuarobotics/Joshua/pull/213"
                    with self.assertRaises(ValidationError):
                        Draft202012Validator(self.schema).validate(device)
                elif mutation == "no_attestation":
                    device["integration"].pop("legacy_attestation")
                elif mutation == "missing_source":
                    device["integration"]["implementations"] = []
                else:
                    device["integration"]["legacy_attestation"] = copy.deepcopy(
                        self.camera()["integration"]["legacy_attestation"]
                    )
                with self.assertRaisesRegex(ValueError, "Integrated|Implemented"):
                    validate_device(device, check_files=False)

    def test_software_legacy_attestation_cannot_override_active_negative(self):
        original = self.devices["alsa-project-alsa-lib"]
        for status in ("unsupported", "regression", "limited"):
            with self.subTest(status=status):
                device = copy.deepcopy(original)
                _, run, review = self.qualified_fixture()
                run["validation_context"] = "joshua_software"
                run["setup"]["subjects"][0]["hardware_id"] = device["id"]
                run["specification"]["kinds"] = ["software"]
                run["specification"]["checks"][0]["capability"] = "audio-capture"
                if status != "limited":
                    run["checks"][0].update(outcome="failed", observed=False)
                    run["result"] = "failed"
                review["capabilities"] = ["audio-capture"]
                review["status"] = status
                device["validation_history"] = [run]
                device["support_history"] = [review]
                with self.assertRaisesRegex(ValueError, "Integrated"):
                    validate_device(device, check_files=False)
                device["integration"]["status"] = "candidate"
                validate_device(device, check_files=False)

    def test_integrated_requires_scoped_reviewed_joshua_evidence(self):
        d, run, review = self.qualified_fixture()
        Draft202012Validator(self.schema).validate(d)
        validate_device(d, check_files=False)
        for mutation in (
            "source-only",
            "context",
            "provenance",
            "unreviewed",
            "configuration",
            "missing-evidence",
            "review-date",
            "unrelated-capability",
        ):
            d, run, review = self.qualified_fixture()
            if mutation == "source-only":
                d["support_history"].pop()
            elif mutation == "context":
                run["validation_context"] = "joshua_software"
            elif mutation == "provenance":
                run["provenance"] = "historical"
            elif mutation == "unreviewed":
                run.update(
                    review_status="unreviewed",
                    validated_at=None,
                    validated_by=None,
                    review_reference=None,
                )
            elif mutation == "configuration":
                run["setup"]["configuration"][0]["sha256"] = None
            elif mutation == "missing-evidence":
                run["evidence"][0]["availability"] = "not_retained"
            elif mutation == "review-date":
                review["validated_at"] = "2026-01-01T00:01:30Z"
            elif mutation == "unrelated-capability":
                d["capabilities"] = ["unrelated"]
            with self.subTest(mutation=mutation), self.assertRaisesRegex(
                ValueError, "Integrated"
            ):
                validate_device(d, check_files=False)

    def test_conflicting_support_review_requires_explicit_supersession(self):
        d, run, review = self.qualified_fixture()
        regression = copy.deepcopy(review)
        regression.update(
            id="synthetic-regression",
            status="regression",
            validated_at="2026-01-01T00:04:00Z",
        )
        d["support_history"].append(regression)
        with self.assertRaisesRegex(ValueError, "Integrated"):
            validate_device(d, check_files=False)
        later = copy.deepcopy(review)
        later.update(
            id="synthetic-recheck",
            supersedes=regression["id"],
            validated_at="2026-01-01T00:05:00Z",
        )
        d["support_history"].append(later)
        validate_device(d, check_files=False)
        later["supersedes"] = "unknown"
        with self.assertRaisesRegex(ValueError, "supersession"):
            validate_device(d, check_files=False)

    def test_software_uses_same_qualification_contract(self):
        d, run, _ = self.qualified_fixture()
        d["kind"] = "software"
        run["validation_context"] = "joshua_software"
        for test in d["validation_history"]:
            test["specification"]["kinds"] = ["software"]
        validate_device(d, check_files=False)

    def test_unknown_marker_and_alias_collision_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            shutil.copytree(CATALOG_ROOT, root, dirs_exist_ok=True)
            marker = root / "qualification/policy.json"
            original = marker.read_text()
            marker.write_text('{"version": 0}')
            with self.assertRaisesRegex(ValueError, "policy"):
                load_devices(root, check_files=False)
            marker.write_text(original)
            d = self.camera()
            d.update(
                id="collision",
                model="Collision",
                aliases=["sPcA2281"],
                validation_history=[],
                support_history=[],
            )
            d.pop("compatibility")
            d["integration"].pop("legacy_attestation", None)
            d["integration"]["status"] = "candidate"
            (root / "collision.json").write_text(json.dumps(d))
            with self.assertRaisesRegex(ValueError, "alias"):
                load_devices(root, check_files=False)

    def test_compatibility_views_preserve_original_measurements_and_order(self):
        models, runs = legacy_exports(self.devices)
        self.assertEqual(len(models["hardware"]), 1)
        self.assertEqual(len(runs["records"]), 2)
        self.assertEqual(runs["records"][0]["results"]["measured_fps"], 8.46)
        self.assertEqual(runs["records"][1]["results"]["received_frames"], 9001)
        self.assertEqual(
            len(runs["records"][1]["results"]["ten_second_window_fps"]), 30
        )
        self.assertEqual(
            runs["records"][0]["evidence"],
            "docs/hardware_catalog/sunplus-spca2281-xwf-1080p.json",
        )

    def test_blank_tester_reviewer_and_wrong_device_fields_fail_schema(self):
        for field in ("executed_by", "validated_by"):
            for user in ("", " ", "\t"):
                d = self.camera()
                d["validation_history"][0][field] = dict(
                    provider="github", username=user, organization=None
                )
                with self.assertRaises(ValidationError):
                    Draft202012Validator(self.schema).validate(d)
        d = self.camera()
        d["category_details"]["mcu"] = "wrong kind"
        with self.assertRaises(ValidationError):
            Draft202012Validator(self.schema).validate(d)

    def test_missing_review_identity_time_reference_or_reversed_times_fail(self):
        for changes in (
            dict(review_status="reviewed"),
            dict(validated_at="2026-11-18T12:00:00Z"),
            dict(
                started_at="2026-11-18T12:00:00Z", completed_at="2026-11-18T11:00:00Z"
            ),
            dict(
                started_at="2026-11-18T12:00:00+01:00",
                completed_at="2026-11-18T13:00:00Z",
            ),
        ):
            d = self.camera()
            d["validation_history"][0].update(changes)
            with self.assertRaises(ValueError):
                validate_device(d, check_files=False)
        d = self.camera()
        d["validation_history"][0].update(
            review_status="reviewed",
            validated_by=dict(
                provider="github", username="reviewer", organization=None
            ),
            validated_at="2026-11-18T12:00:00Z",
            review_reference="https://github.com/example/project/pull/1",
        )
        validate_device(d, check_files=False)

    def test_unknown_provenance_and_false_passes_fail(self):
        for mutation in (
            "unknown",
            "complete",
            "observed",
            "overall",
            "duplicate",
            "missing",
        ):
            d = self.camera()
            test = d["validation_history"][0]
            if mutation == "unknown":
                test["unknowns"].pop("executed_by")
            if mutation == "complete":
                test["provenance"] = "complete"
            if mutation == "observed":
                test["checks"][0]["observed"] = False
            if mutation == "overall":
                test["result"] = "failed"
            if mutation == "duplicate":
                d["validation_history"].append(copy.deepcopy(test))
            if mutation == "missing":
                test["checks"] = []
            with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                validate_device(d, check_files=False)

    def test_support_claims_require_passing_checks_from_their_own_cited_runs(self):
        for status in ("supported", "limited"):
            for capability, run_id, accepted in (
                ("uart", "am243-vendor-hello-world-undated", True),
                ("ethercat", "am243-vendor-ethercat-undated", True),
                ("uart", "am243-vendor-ethercat-undated", False),
                ("uart", "am243-vendor-lrw-failure-undated", False),
                ("ethercat", "am243-vendor-lrw-failure-undated", False),
            ):
                with self.subTest(status=status, capability=capability, run_id=run_id):
                    device = copy.deepcopy(self.devices["ti-lp-am243"])
                    device["integration"]["status"] = "candidate"
                    review = copy.deepcopy(device["support_history"][0])
                    review.update(
                        id="reviewed-uart",
                        status=status,
                        capabilities=["uart"],
                        run_ids=["am243-vendor-hello-world-undated"],
                        validated_by=dict(
                            provider="github", username="reviewer", organization=None
                        ),
                        validated_at="2026-11-18T12:00:00Z",
                        review_reference="https://github.com/example/project/pull/1",
                    )
                    device["support_history"].append(review)
                    claim = copy.deepcopy(review)
                    claim.update(
                        id="separate-claim",
                        capabilities=[capability],
                        run_ids=[run_id],
                    )
                    device["support_history"].append(claim)
                    Draft202012Validator(self.schema).validate(device)
                    if accepted:
                        validate_device(device, check_files=False)
                    else:
                        with self.assertRaisesRegex(ValueError, "cited runs"):
                            validate_device(device, check_files=False)

    def test_independent_reproduction_requires_distinct_provider_accounts(self):
        for provider, original_user, second_provider, second_user, accepted in (
            ("github", "SameAccount", "github", "SameAccount", False),
            ("github", "SameAccount", "github", "sameaccount", False),
            ("github", "SameAccount", "github", "another-account", True),
            ("other", "SameAccount", "other", "SameAccount", False),
            ("other", "SameAccount", "other", "sameaccount", True),
            ("github", "SameAccount", "other", "SameAccount", True),
        ):
            with self.subTest(
                provider=provider, second_provider=second_provider, user=second_user
            ):
                device = self.camera()
                original = device["validation_history"][0]
                original["executed_by"] = dict(
                    provider=provider, username=original_user, organization="Lab A"
                )
                reproduction = copy.deepcopy(original)
                reproduction.update(
                    id="reproduction",
                    reproduces=original["id"],
                    review_status="independently_reproduced",
                    executed_by=dict(
                        provider=second_provider,
                        username=second_user,
                        organization="Lab B",
                    ),
                    validated_by=dict(
                        provider="github", username="reviewer", organization=None
                    ),
                    validated_at="2026-11-18T12:00:00Z",
                    review_reference="https://github.com/example/project/pull/1",
                )
                device["validation_history"].append(reproduction)
                Draft202012Validator(self.schema).validate(device)
                if accepted:
                    validate_device(device, check_files=False)
                else:
                    with self.assertRaisesRegex(
                        ValueError, "distinct recorded operators"
                    ):
                        validate_device(device, check_files=False)

    def test_inline_evidence_tampering_and_unknown_setup_subject_fail(self):
        d = self.camera()
        d["validation_history"][0]["evidence"][0]["notes"] += "changed"
        with self.assertRaises(ValueError):
            validate_device(d, check_files=False)
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory)
            shutil.copytree(CATALOG_ROOT, target, dirs_exist_ok=True)
            p = target / "sunplus-spca2281-xwf-1080p.json"
            d = self.camera()
            d["validation_history"][0]["setup"]["subjects"][0][
                "hardware_id"
            ] = "missing"
            p.write_text(json.dumps(d))
            with self.assertRaises(ValueError):
                load_devices(target, check_files=False)

    def test_queries_are_device_first_and_history_paginates(self):
        result = query_catalog()
        validate_query_report(result)
        self.assertEqual(len(result["data"]["entries"]), 14)
        self.assertNotIn("notes", json.dumps(result["data"]["entries"]))
        self.assertEqual(
            query_catalog(kind="camera")["data"]["entries"][0]["id"],
            "sunplus-spca2281-xwf-1080p",
        )
        seen = []
        cursor = None
        while True:
            filters = dict(view="history", hardware_id="ti-lp-am243", limit=2)
            if cursor:
                filters["cursor"] = cursor
            page = query_catalog(**filters)
            validate_query_report(page)
            self.assertEqual(page["status_code"], "OK")
            seen += [t["id"] for t in page["data"]["entries"]]
            cursor = page["data"]["next_cursor"]
            if not cursor:
                break
        self.assertEqual(len(seen), 9)
        self.assertEqual(len(set(seen)), 9)
        self.assertEqual(
            len(query_catalog(view="history", result="failed")["data"]["entries"]), 4
        )
        self.assertEqual(
            query_catalog(view="history", validated_by="unknown")["data"]["entries"], []
        )

    def test_invalid_filters_stale_cursors_and_budgets_return_explicit_errors(self):
        for filters in (
            {"limit": True},
            {"limit": 0},
            {"limit": "1"},
            {"view": "runs"},
            {"entity": "models"},
            {"query": " "},
            {"query": "\x00"},
            {"result": "passed"},
            {"cursor": "bad"},
        ):
            result = query_catalog(**filters)
            self.assertEqual(result["status_code"], "INVALID_ARGUMENT")
            validate_query_report(result)
        first = query_catalog(view="history", hardware_id="ti-lp-am243", limit=1)
        self.assertEqual(
            query_catalog(
                view="history",
                hardware_id="pjrc-teensy-41",
                cursor=first["data"]["next_cursor"],
            )["status_code"],
            "INVALID_ARGUMENT",
        )
        for key, value in [
            ("MAX_RESPONSE_BYTES", 100),
            ("MAX_RECORD_BYTES", 100),
            ("MAX_RECORDS", 1),
            ("MAX_CATALOG_BYTES", 100),
        ]:
            with patch("tools.hardware_catalog." + key, value):
                self.assertEqual(query_catalog()["status_code"], "RESOURCE_EXHAUSTED")

    def test_adding_one_file_is_discovered_without_other_metadata_updates(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            shutil.copytree(CATALOG_ROOT, root, dirs_exist_ok=True)
            d = self.camera()
            d.update(
                id="another-camera",
                model="Another camera",
                aliases=[],
                validation_history=[],
                support_history=[],
            )
            d.pop("compatibility", None)
            d["integration"].pop("legacy_attestation", None)
            d["integration"]["status"] = "candidate"
            (root / "another-camera.json").write_text(json.dumps(d))
            self.assertEqual(len(load_devices(root, check_files=False)), 15)

    def test_history_allows_append_and_integration_notes_but_preserves_past_tests(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            folder = root / "docs/hardware_catalog"
            folder.mkdir(parents=True)
            device = self.camera()
            file = folder / (device["id"] + ".json")
            file.write_text(json.dumps(device))

            def git(*args):
                return subprocess.run(
                    ["git", "-C", str(root), *args],
                    capture_output=True,
                    text=True,
                    check=True,
                ).stdout.strip()

            git("init")
            git("config", "user.name", "Fixture")
            git("config", "user.email", "fixture@example.invalid")
            git("add", ".")
            git("commit", "-m", "fixture")
            base = git("rev-parse", "HEAD")
            device["integration"]["support_scope"] = "Updated current integration notes"
            added = copy.deepcopy(device["validation_history"][0])
            added["id"] = "new-test"
            device["validation_history"].append(added)
            file.write_text(json.dumps(device))
            check_history(base, root)
            device["validation_history"][0]["result"] = "failed"
            file.write_text(json.dumps(device))
            with self.assertRaises(ValueError):
                check_history(base, root)
            file.unlink()
            with self.assertRaises(ValueError):
                check_history(base, root)

    def test_scaffold_creates_one_device_and_never_overwrites(self):
        with tempfile.TemporaryDirectory() as directory:
            file = Path(directory, "new.json")
            args = [
                str(self.cli),
                "--new",
                "--id",
                "new-board",
                "--output",
                str(file),
            ]
            run = subprocess.run(args, capture_output=True, text=True)
            self.assertEqual(run.returncode, 0, run.stderr)
            before = file.read_bytes()
            self.assertEqual(json.loads(before)["validation_history"], [])
            self.assertEqual(json.loads(before)["kind"], "board")
            self.assertNotEqual(subprocess.run(args, capture_output=True).returncode, 0)
            self.assertEqual(file.read_bytes(), before)

    def test_cli_queries_honor_explicit_kind_without_filtering_by_default(self):
        for view, kind, count in (
            ("devices", None, 14),
            ("devices", "camera", 1),
            ("devices", "board", 4),
            ("devices", "actuator", 1),
            ("devices", "software", 5),
            ("devices", "host", 2),
            ("history", None, 13),
            ("history", "camera", 2),
        ):
            with self.subTest(view=view, kind=kind):
                args = [str(self.cli), "--query", view]
                if kind:
                    args += ["--kind", kind]
                entries = []
                cursor = None
                while True:
                    run = subprocess.run(
                        args + (["--cursor", cursor] if cursor else []),
                        capture_output=True,
                        text=True,
                    )
                    self.assertEqual(run.returncode, 0, run.stderr)
                    report = json.loads(run.stdout)
                    validate_query_report(report)
                    self.assertEqual(report["status_code"], "OK")
                    entries.extend(report["data"]["entries"])
                    cursor = report["data"]["next_cursor"]
                    if not cursor:
                        break
                self.assertEqual(len(entries), count)
                if kind:
                    for entry in entries:
                        actual_kind = (
                            entry["kind"]
                            if view == "devices"
                            else self.devices[entry["hardware_id"]]["kind"]
                        )
                        self.assertEqual(actual_kind, kind)


if __name__ == "__main__":
    unittest.main()
