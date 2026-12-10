package main

import (
	_ "embed"
	"fmt"
	"html/template"
	"log"
	"net/http"
	"os"
	"path/filepath"
	"regexp"
	"slices"
	"strings"
	"sync"
	"syscall"
	"time"
)

//go:embed page.html
var markup string
var page = template.Must(template.New("page").Parse(markup))

type row struct{ Name, Label string }
type hour struct {
	Label string
	Rows  []row
	Open  bool
}
type view struct {
	Camera, Date, Day, Yesterday string
	Selected, Older, Newer       row
	WarmTheme, Saved, CanSave    bool
	Autoplay                     bool
	Hours                        []hour
	Count                        int
}

func viewer(dir string, users []string, zone *time.Location, cameraName, cameraLabel, moments string) http.HandlerFunc {
	filename := regexp.MustCompile("^[0-9]{12}_" + regexp.QuoteMeta(cameraName) + "(__[0-9]+)?[.]mp4$")
	var saving sync.Mutex
	return func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Cache-Control", "private, no-store")
		w.Header().Set("X-Content-Type-Options", "nosniff")
		user := r.Header.Get("Tailscale-User-Login")
		if user == "" || !slices.Contains(users, user) {
			http.Error(w, "Access denied", 403)
			return
		}
		if name, ok := strings.CutPrefix(r.URL.Path, "/save/"); ok && moments != "" {
			if r.Method != http.MethodPost {
				w.WriteHeader(http.StatusMethodNotAllowed)
				return
			}
			if !filename.MatchString(name) {
				http.NotFound(w, r)
				return
			}
			saving.Lock()
			err := saveMoment(dir, moments, name)
			saving.Unlock()
			if err != nil {
				switch {
				case os.IsNotExist(err):
					http.Error(w, "Clip expired", 410)
				case err == errSpace:
					http.Error(w, "Too little free space to save this moment. You can still download the clip.", 507)
				default:
					log.Printf("Saving moment: %v", err)
					http.Error(w, "Could not save moment", 500)
				}
				return
			}
			http.Redirect(w, r, "/?saved=1&play="+name, http.StatusSeeOther)
			return
		}
		if r.Method != "GET" && r.Method != "HEAD" {
			w.WriteHeader(405)
			return
		}
		if r.URL.Path != "/" {
			route, name, ok := strings.Cut(strings.TrimPrefix(r.URL.Path, "/"), "/")
			baseDir := dir
			if savedRoute, saved := strings.CutPrefix(route, "saved-"); saved && moments != "" {
				route, baseDir = savedRoute, moments
			}
			if !ok || (route != "clip" && route != "download") || !filename.MatchString(name) {
				http.NotFound(w, r)
				return
			}
			f, e := os.OpenFile(filepath.Join(baseDir, name), os.O_RDONLY|syscall.O_NOFOLLOW|syscall.O_NONBLOCK, 0)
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
		saved := moments != "" && r.URL.Query().Get("saved") == "1"
		listDir := dir
		if saved {
			listDir = moments
		}
		entries, e := os.ReadDir(listDir)
		if e != nil {
			http.Error(w, "Recording folder unavailable", 503)
			return
		}
		today := time.Now().In(zone)
		data := view{CanSave: moments != "", Saved: saved, Camera: cameraLabel, WarmTheme: cameraName == "webcam", Date: date, Day: d.Format("Monday, Jan 2"), Yesterday: today.AddDate(0, 0, -1).Format(time.DateOnly)}
		var rows []row
		selected := 0
		play := r.URL.Query().Get("play")
		found := play == ""
		for i := len(entries) - 1; i >= 0; i-- {
			entry := entries[i]
			name := entry.Name()
			if !entry.Type().IsRegular() || (!saved && !strings.HasPrefix(name, d.Format("20060102"))) || !filename.MatchString(name) {
				continue
			}
			stamp, e := time.Parse("200601021504", name[:12])
			if e != nil {
				continue
			}
			label := stamp.Format("3:04 PM")
			if _, suffix, ok := strings.Cut(strings.TrimSuffix(name, ".mp4"), "__"); ok {
				label += " · clip " + suffix
			}
			item := row{name, label}
			group := stamp.Format("3 PM")
			if saved {
				group = stamp.Format("Jan 2, 2006 · 3 PM")
			}
			if len(data.Hours) == 0 || data.Hours[len(data.Hours)-1].Label != group {
				data.Hours = append(data.Hours, hour{Label: group})
			}
			h := &data.Hours[len(data.Hours)-1]
			h.Rows = append(h.Rows, item)
			if play == name || (play == "" && len(rows) == 0) {
				selected = len(rows)
				h.Open = true
			}
			rows = append(rows, item)
			found = found || play == name
		}
		if !found {
			http.Error(w, "Clip expired", 410)
			return
		}
		w.Header().Set("Content-Type", "text/html; charset=utf-8")
		data.Count = len(rows)
		if len(rows) > 0 {
			data.Selected = rows[selected]
			if saved {
				stamp, _ := time.Parse("200601021504", data.Selected.Name[:12])
				data.Day = stamp.Format("Monday, Jan 2, 2006")
			}
			data.Autoplay = play != ""
			if selected > 0 {
				data.Newer = rows[selected-1]
			}
			if selected+1 < len(rows) {
				data.Older = rows[selected+1]
			}
		}
		page.Execute(w, data)
	}
}
func main() {
	zone, e := time.LoadLocation("America/Los_Angeles")
	if e != nil {
		log.Fatal(e)
	}
	camera := os.Getenv("RECORDING_CAMERA")
	if camera == "" {
		camera = "ircam"
	}
	label := os.Getenv("RECORDING_CAMERA_LABEL")
	if label == "" {
		label = camera
		if camera == "ircam" {
			label = "IR camera"
		}
	}
	s := http.Server{Addr: "127.0.0.1:9074", Handler: http.NewCrossOriginProtection().Handler(viewer(os.Getenv("RECORDINGS"), strings.Split(os.Getenv("VIEWERS"), ","), zone, camera, label, os.Getenv("STATE_DIRECTORY"))), ReadHeaderTimeout: 5 * time.Second}
	log.Fatal(s.ListenAndServe())
}
