# Contributor copyright assignment

## Current status

The repository's [contribution rights and licensing rules](../AGENTS.md#contribution-rights-and-licensing)
apply now. The automated assignment workflow is **not active**. The offline
preview in this repository uses synthetic fixtures only; it cannot collect
a signature, verify a claim of ownership, or authorize merging a contribution.
No agreement is executed by opening a PR, clicking a PR checkbox, or signing
off a commit.

The intended assignment is limited to eligible original contributions that the
project accepts, by agreement with the actual rights holder. It preserves
authorship credit and applicable prior Apache/MIT grants, and provides for a
license back to the contributor for their own original contribution. It does
not transfer unrelated work, third-party rights, patents, equity, employment
rights, or compensation by implication. The legal recipient and final contract
must be confirmed; this document is not that contract.

## Contributor and maintainer workflow

1. Open a PR and identify original content, co-authors, previously licensed
   material and its source/license, including any employer or other rights
   holder. Send uncertain or private rights information to a maintainer
   privately; do not attach contracts, personal details, or confidential code
   to GitHub.
2. A maintainer determines whether a valid assignment is needed for each
   contributor and scope, or documents a reviewed exception for material
   that needs no assignment (for example, genuinely noncopyrightable trivial
   changes or previously licensed third-party content). Third-party
   obligations remain independently applicable. Size alone does not determine
   an exception.
3. After activation, the intended first-time signing flow routes the actual
   holder, or its authorized signer, to the reviewed version of the agreement.
   A repeat contributor uses the previously executed agreement where its
   scope and applicable version cover the contribution; a new rightsholder,
   changed coverage or new required agreement version triggers private
   review. A contributor's identity alone is not proof of authority to assign.
4. The maintainer verifies identity, authority, assent, agreement version,
   acceptance conditions and scope. An authorized project signer completes
   the agreement where required. Keep executed agreements and evidence in
   restricted storage separate from the public repository. The reviewer
   records only a minimal verification result against the current PR head;
   assignment transfers take effect under the terms of the signed instrument,
   not through this status check.
5. When enabled, a trusted bot may supply a required merge status only after
   all verified decisions for the current PR head are complete. A new commit,
   additional contributor, missing or ambiguous identity, stale version,
   unreviewed exemption, or verification outage must result in rechecking
   rather than treating the prior check as authorization.

## Historical contributors

The future-PR workflow does not retroactively transfer ownership. Maintainers
privately inventory surviving relevant original work, reconcile author aliases
and joint or corporate rights holders, evaluate copyrightability and prior
licenses, and obtain reviewed signed agreements for eligible work. Record
identified PRs, commit ranges, paths and dates in a historical schedule,
along with relevant exclusions and future repository scope and effective
dates as applicable. Record verified exceptions, prior applicable permissions,
or removal separately. Preserve original notices; a commit count, Git history
cleanup, or copyright header cannot resolve chain of title. Do not publish
historical agreement records or personal data.

## Offline preview contract

The preview checker consumes a snapshot that a future trusted verifier would
assemble for one repository, pull request, and exact head SHA. Its inputs are
not a signature or an attestation. Never pass contributor-controlled files,
comments, labels, fork metadata alone, or records supplied by an untrusted
workflow as the authority for this input.

- `repository`, `pr`, `head`, and `agreement_version` must match independently
  supplied expected values.
- `inventory_complete` must be true only when the trusted verifier has
  enumerated all covered contributing identities and reconciled relevant
  co-authors, external rights holders and otherwise ambiguous attribution.
- `participants` is a nonempty list of unique opaque identifiers and
  `decisions` has exactly one entry per participant. Each decision has
  `verified: true`, the same `head` and `agreement_version`, and `decision`
  equal to `assignment` or `approved_exception`. A verified assignment
  decision means the responsible human or authorized verifier has already
  established the actual holder, signed instrument, and coverage for this
  head; an exception decision means a maintainer has reviewed the necessary
  evidence for this head. The checker itself cannot establish those facts.
- Exit 0 means the preview contract is satisfied; exit 1 means pending,
  incomplete or stale; exit 2 means unreadable or malformed JSON. Output
  contains only generic status; no record content or participant identity.

The CLI takes `--snapshot`, `--repository`, `--pr`, `--head` and `--version`.
Use its synthetic test entry point:

```bash
python3 hooks/contribution_assignment_preview_test.py
```

Regular CI runs those synthetic tests without secrets, signing requests,
private records or a PR status attesting to real assignment. No live bot is
installed; no contributor is blocked by a required assignment status.

## Activation prerequisites

Before enabling a live signing or merge gate:

- Confirm the actual legal recipient, authorized signers, approved agreement
  and historical schedule, any applicable employer permissions, license-back
  and prior license treatment with counsel.
- Choose and separately authorize a trusted signature provider and restricted
  record store, including retention/access controls and secure identity
  reconciliation. Verify the provider's actual agreement versioning and
  signature evidence; do not send personal contracts through public CI.
- Implement and review the verifier and status publisher independently of PR
  code. Fetch complete paginated commit and co-author evidence for the exact
  head through a trusted server-side integration. Never execute fork or PR
  code with signing credentials, write permissions, or private records.
  Use minimum permissions, verify event authenticity, re-read head before
  publishing, avoid public record details, and fail closed on ambiguity or
  unavailable verification. Only pin an approved trusted application's status
  as required; the ordinary CI job cannot be used as that status.
- Exercise staged signed/unsigned, multiple holders, unverified exemption,
  changed head/version, denied identity, and unavailable-provider scenarios.
  Review historical clearance separately, then explicitly authorize settings
  and rollout. Do not activate a blanket gate before there is a usable
  reviewed contributor signing process.
