package main

import (
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

func TestRoutes(t *testing.T) {
	dir := t.TempDir()
	name := "202612091942_ircam.mp4"
	if err := os.WriteFile(filepath.Join(dir, name), []byte("0123456789"), 0600); err != nil {
		t.Fatal(err)
	}
	h := viewer(dir, []string{"family"}, time.UTC, "ircam", "IR camera", "")
	for _, c := range []struct {
		url, user string
		status    int
		body      string
	}{{"/?date=2026-12-09", "family", 200, "7:42 PM"}, {"/clip/" + name, "family", 206, "234"}, {"/download/" + name, "family", 206, "234"}, {"/clip/202612091943_ircam.mp4", "family", 410, "Clip expired"}, {"/", "other", 403, "Access denied"}, {"/clip/" + name, "other", 403, "Access denied"}, {"/download/" + name, "", 403, "Access denied"}, {"/clip/.inprogress", "family", 404, "404"}} {
		r := httptest.NewRequest("GET", c.url, nil)
		r.Header.Set("Tailscale-User-Login", c.user)
		r.Header.Set("Range", "bytes=2-4")
		w := httptest.NewRecorder()
		h(w, r)
		if w.Code != c.status || !strings.Contains(w.Body.String(), c.body) {
			t.Fatal(c, w.Code, w.Body.String())
		}
	}
}

func TestWebcamViewer(t *testing.T) {
	dir := t.TempDir()
	for _, name := range []string{"202612091942_webcam.mp4", "202612091942_ircam.mp4"} {
		if err := os.WriteFile(filepath.Join(dir, name), []byte("clip"), 0600); err != nil {
			t.Fatal(err)
		}
	}
	h := viewer(dir, []string{"family"}, time.UTC, "webcam", "Webcam", "")
	r := httptest.NewRequest("GET", "/?date=2026-12-09", nil)
	r.Header.Set("Tailscale-User-Login", "family")
	w := httptest.NewRecorder()
	h(w, r)
	body := w.Body.String()
	if w.Code != 200 || !strings.Contains(body, "Webcam recordings") || !strings.Contains(body, "_webcam.mp4") || strings.Contains(body, "_ircam.mp4") {
		t.Fatal(w.Code, body)
	}
}

func TestSavedMomentSurvivesRetention(t *testing.T) {
	dir, saved := t.TempDir(), t.TempDir()
	name := "202612091942_webcam.mp4"
	path := filepath.Join(dir, name)
	if err := os.WriteFile(path, []byte("test clip"), 0600); err != nil {
		t.Fatal(err)
	}
	h := viewer(dir, []string{"family"}, time.UTC, "webcam", "Webcam", saved)
	request := func(method, url, user string, status int, contains string) {
		t.Helper()
		r := httptest.NewRequest(method, url, nil)
		r.Header.Set("Tailscale-User-Login", user)
		w := httptest.NewRecorder()
		h(w, r)
		if w.Code != status || !strings.Contains(w.Body.String(), contains) {
			t.Fatalf("%s %s: %d %s", method, url, w.Code, w.Body.String())
		}
	}
	request("POST", "/save/"+name, "other", 403, "")
	request("GET", "/save/"+name, "family", 405, "")
	request("POST", "/save/"+name, "family", 303, "")
	if err := os.Remove(path); err != nil {
		t.Fatal(err)
	}
	request("POST", "/save/"+name, "family", 303, "")
	request("GET", "/?saved=1", "family", 200, "/saved-clip/"+name)
	request("GET", "/saved-download/"+name, "family", 200, "test clip")
	request("GET", "/saved-clip/"+name, "other", 403, "")
	request("GET", "/clip/"+name, "family", 410, "")
}
