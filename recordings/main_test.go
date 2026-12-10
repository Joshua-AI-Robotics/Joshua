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
	h := viewer(dir, []string{"family"}, time.UTC)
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
