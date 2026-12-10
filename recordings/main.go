package main

import (
	"fmt"
	"html/template"
	"log"
	"net/http"
	"os"
	"path/filepath"
	"regexp"
	"slices"
	"strings"
	"syscall"
	"time"
)

var filename = regexp.MustCompile("^[0-9]{12}_(ircam|webcam)(__[0-9]+)?[.]mp4$")
var page = template.Must(template.New("page").Parse(`<!doctype html><meta name="viewport" content="width=device-width,initial-scale=1"><title>Recordings</title><style>body{font:18px system-ui;max-width:42em;margin:auto;padding:1em;color:#172b36;background:#f3f6f7}a{color:#005377;padding:.45em}li{padding:.8em 0;border-bottom:1px solid #ccd6da}ul{list-style:none;padding:0}video{width:100%}button,input{font:inherit}</style><h1>Recordings</h1><form><label>Los Angeles date <input required type=date name=date value="{{.Date}}"></label> <button>Show</button> <a href="/">Today</a></form>{{if .Play}}<h2>{{.Play}}</h2><video controls playsinline preload="metadata" src="/clip/{{.Play}}" onerror="this.after('Playback unavailable. The clip may have expired.');this.hidden=true"></video>{{end}}<ul>{{range .Rows}}<li>{{.Label}} <a href="/?date={{$.Date}}&amp;play={{.Name}}">Play</a> <a download href="/download/{{.Name}}">Download</a></li>{{else}}<li>No recordings for this date.</li>{{end}}</ul>`))

type row struct{ Name, Label string }

func viewer(dir string, users []string, zone *time.Location) http.HandlerFunc {
	return func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Cache-Control", "private, no-store")
		w.Header().Set("X-Content-Type-Options", "nosniff")
		user := r.Header.Get("Tailscale-User-Login")
		if user == "" || !slices.Contains(users, user) {
			http.Error(w, "Access denied", 403)
			return
		}
		if r.Method != "GET" && r.Method != "HEAD" {
			w.WriteHeader(405)
			return
		}
		if r.URL.Path != "/" {
			route, name, ok := strings.Cut(strings.TrimPrefix(r.URL.Path, "/"), "/")
			if !ok || (route != "clip" && route != "download") || !filename.MatchString(name) {
				http.NotFound(w, r)
				return
			}
			f, e := os.OpenFile(filepath.Join(dir, name), os.O_RDONLY|syscall.O_NOFOLLOW|syscall.O_NONBLOCK, 0)
			if e != nil {
				http.Error(w, "Clip expired", 410)
				return
			}
			defer f.Close()
			info, e := f.Stat()
			if e != nil || !info.Mode().IsRegular() {
				http.NotFound(w, r)
				return
			}
			if route == "download" {
				w.Header().Set("Content-Disposition", fmt.Sprintf("attachment; filename=%q", name))
			}
			w.Header().Set("Content-Type", "video/mp4")
			http.ServeContent(w, r, name, info.ModTime(), f)
			return
		}
		date := r.URL.Query().Get("date")
		if date == "" {
			date = time.Now().In(zone).Format(time.DateOnly)
		}
		d, e := time.Parse(time.DateOnly, date)
		if e != nil {
			http.Error(w, "Invalid date", 400)
			return
		}
		entries, e := os.ReadDir(dir)
		if e != nil {
			http.Error(w, "Recording folder unavailable", 503)
			return
		}
		var rows []row
		play := r.URL.Query().Get("play")
		found := play == ""
		for i := len(entries) - 1; i >= 0; i-- {
			entry := entries[i]
			name := entry.Name()
			if !entry.Type().IsRegular() || !strings.HasPrefix(name, d.Format("20060102")) || !filename.MatchString(name) {
				continue
			}
			stamp, e := time.Parse("200601021504", name[:12])
			if e != nil {
				continue
			}
			rows = append(rows, row{name, stamp.Format("3:04 PM") + " · " + strings.TrimSuffix(name[13:], ".mp4")})
			found = found || play == name
		}
		if !found {
			http.Error(w, "Clip expired", 410)
			return
		}
		w.Header().Set("Content-Type", "text/html; charset=utf-8")
		page.Execute(w, struct {
			Date, Play string
			Rows       []row
		}{date, play, rows})
	}
}
func main() {
	zone, e := time.LoadLocation("America/Los_Angeles")
	if e != nil {
		log.Fatal(e)
	}
	s := http.Server{Addr: "127.0.0.1:9074", Handler: viewer(os.Getenv("RECORDINGS"), strings.Split(os.Getenv("VIEWERS"), ","), zone), ReadHeaderTimeout: 5 * time.Second}
	log.Fatal(s.ListenAndServe())
}
