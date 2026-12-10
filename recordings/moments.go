package main

import (
	"errors"
	"io"
	"os"
	"path/filepath"
	"syscall"
)

var errSpace = errors.New("insufficient space for a saved moment")

func saveMoment(recordings, moments, name string) error {
	target := filepath.Join(moments, name)
	if _, err := os.Stat(target); err == nil {
		return nil
	}
	source, err := os.OpenFile(filepath.Join(recordings, name), os.O_RDONLY|syscall.O_NOFOLLOW|syscall.O_NONBLOCK, 0)
	if err != nil {
		return err
	}
	defer source.Close()
	info, err := source.Stat()
	if err != nil {
		return err
	}
	if !info.Mode().IsRegular() {
		return os.ErrInvalid
	}
	var fs syscall.Statfs_t
	if err := syscall.Statfs(moments, &fs); err != nil {
		return err
	}
	available := int64(fs.Bavail)*fs.Bsize - info.Size()
	if available < int64(fs.Blocks/5)*fs.Bsize+64*1024*1024 {
		return errSpace
	}
	temp, err := os.CreateTemp(moments, ".saving-*")
	if err != nil {
		return err
	}
	defer os.Remove(temp.Name())
	defer temp.Close()
	if _, err := io.Copy(temp, source); err != nil {
		return err
	}
	if err := temp.Sync(); err != nil {
		return err
	}
	if err := os.Link(temp.Name(), target); err != nil && !os.IsExist(err) {
		return err
	}
	return nil
}
