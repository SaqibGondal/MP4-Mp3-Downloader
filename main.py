import json
import os
import threading
from datetime import datetime
from urllib.request import urlopen

from kivy.app import App
from kivy.clock import Clock
from kivy.core.clipboard import Clipboard
from kivy.core.window import Window
from kivy.graphics import Color, Rectangle
from kivy.metrics import dp
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.button import Button
from kivy.uix.checkbox import CheckBox
from kivy.uix.image import CoreImage
from kivy.uix.image import Image as KivyImage
from kivy.uix.label import Label
from kivy.uix.popup import Popup
from kivy.uix.progressbar import ProgressBar
from kivy.uix.scrollview import ScrollView
from kivy.uix.spinner import Spinner
from kivy.uix.tabbedpanel import TabbedPanel, TabbedPanelItem
from kivy.uix.textinput import TextInput
from kivy.utils import platform

import yt_dlp

FORMAT_OPTIONS = ["MP4", "MP3", "Only Audio", "Only Video"]


def format_duration(seconds):
    if not seconds:
        return "Unknown"
    seconds = int(seconds)
    hrs = seconds // 3600
    mins = (seconds % 3600) // 60
    secs = seconds % 60
    if hrs > 0:
        return f"{hrs}:{mins:02d}:{secs:02d}"
    return f"{mins:02d}:{secs:02d}"


def format_size(bytes_val):
    if not bytes_val:
        return "Size N/A"
    mb = bytes_val / (1024 * 1024)
    if mb >= 1024:
        return f"{mb / 1024:.2f} GB"
    return f"{mb:.1f} MB"


def estimate_mp4_size(formats):
    if not formats:
        return "Est. MP4: N/A"
    best_v = 0
    best_a = 0
    single_mp4 = 0
    for f in formats:
        ext = f.get("ext")
        vcodec = f.get("vcodec")
        acodec = f.get("acodec")
        size = f.get("filesize") or f.get("filesize_approx") or 0
        if ext == "mp4" and vcodec != "none" and acodec != "none":
            single_mp4 = max(single_mp4, size)
        if ext == "mp4" and vcodec != "none":
            best_v = max(best_v, size)
        if ext in ("m4a", "mp4") and acodec != "none" and vcodec == "none":
            best_a = max(best_a, size)
    combined = best_v + best_a
    chosen = max(single_mp4, combined)
    if chosen > 0:
        return f"Est. MP4: ~{format_size(chosen)}"
    return "Est. MP4: N/A"


def get_default_download_dir():
    if platform == "android":
        try:
            from android.storage import primary_external_storage_path
            dl_dir = os.path.join(primary_external_storage_path(), "Download", "SmartMediaDownloader")
        except Exception:
            dl_dir = "/sdcard/Download/SmartMediaDownloader"
    else:
        dl_dir = os.path.join(os.path.expanduser("~"), "Downloads", "SmartMediaDownloader")
    os.makedirs(dl_dir, exist_ok=True)
    return dl_dir


def show_alert(title, message):
    content = BoxLayout(orientation="vertical", padding=dp(14), spacing=dp(10))
    lbl = Label(
        text=message,
        text_size=(dp(300), None),
        halign="left",
        valign="middle",
    )
    lbl.bind(texture_size=lambda inst, val: setattr(inst, "height", val[1] + dp(10)))
    btn = Button(text="OK", size_hint_y=None, height=dp(42))
    popup = Popup(title=title, content=content, size_hint=(0.88, None), height=dp(240))
    btn.bind(on_release=popup.dismiss)
    content.add_widget(lbl)
    content.add_widget(btn)
    popup.open()


class MediaDownloaderRoot(TabbedPanel):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.do_default_tab = False
        self.tab_width = dp(160)

        Window.clearcolor = (0.118, 0.118, 0.180, 1)

        self.save_folder = get_default_download_dir()
        app = App.get_running_app()
        data_dir = app.user_data_dir if app and getattr(app, "user_data_dir", None) else os.getcwd()
        os.makedirs(data_dir, exist_ok=True)
        self.history_file = os.path.join(data_dir, "download_history.json")

        self.items = []
        self.history_data = self._load_history()

        self.downloader_tab = TabbedPanelItem(text="Downloader")
        self.history_tab = TabbedPanelItem(text="History")
        self.add_widget(self.downloader_tab)
        self.add_widget(self.history_tab)

        self._build_downloader_ui()
        self._build_history_ui()
        self._refresh_history_list()

        if platform == "android":
            Clock.schedule_once(lambda dt: self._request_android_permissions(), 0.5)

    def _request_android_permissions(self):
        try:
            from android.permissions import Permission, request_permissions
            request_permissions([
                Permission.INTERNET,
                Permission.READ_EXTERNAL_STORAGE,
                Permission.WRITE_EXTERNAL_STORAGE,
            ])
        except Exception:
            pass

    def _build_downloader_ui(self):
        root_box = BoxLayout(orientation="vertical", padding=dp(10), spacing=dp(8))

        folder_box = BoxLayout(orientation="horizontal", size_hint_y=None, height=dp(34), spacing=dp(6))
        self.folder_lbl = Label(
            text=f"Save To: {self.save_folder}",
            font_size="12sp",
            halign="left",
            valign="middle",
            shorten=True,
            shorten_from="left",
        )
        self.folder_lbl.bind(size=lambda inst, val: setattr(inst, "text_size", val))
        folder_box.add_widget(self.folder_lbl)
        root_box.add_widget(folder_box)

        url_box = BoxLayout(orientation="horizontal", size_hint_y=None, height=dp(44), spacing=dp(6))
        self.url_input = TextInput(
            hint_text="Paste video or playlist URL here...",
            multiline=False,
            size_hint_x=0.56,
        )
        paste_btn = Button(text="Paste & Fetch", size_hint_x=0.24, font_size="12sp")
        paste_btn.bind(on_release=lambda *_: self.paste_and_fetch())

        self.fetch_btn = Button(text="Fetch", size_hint_x=0.20, font_size="12sp")
        self.fetch_btn.bind(on_release=lambda *_: self.start_fetch())

        url_box.add_widget(self.url_input)
        url_box.add_widget(paste_btn)
        url_box.add_widget(self.fetch_btn)
        root_box.add_widget(url_box)

        ctrl_box = BoxLayout(orientation="horizontal", size_hint_y=None, height=dp(40), spacing=dp(6))
        btn_all = Button(text="All", size_hint_x=0.16, font_size="12sp")
        btn_all.bind(on_release=lambda *_: self.set_all_selected(True))

        btn_none = Button(text="None", size_hint_x=0.16, font_size="12sp")
        btn_none.bind(on_release=lambda *_: self.set_all_selected(False))

        self.global_fmt_spinner = Spinner(
            text="MP4",
            values=FORMAT_OPTIONS,
            size_hint_x=0.28,
            font_size="12sp",
        )

        btn_apply = Button(text="Apply", size_hint_x=0.18, font_size="12sp")
        btn_apply.bind(on_release=lambda *_: self.apply_format_to_selected())

        self.count_lbl = Label(text="0 items", size_hint_x=0.22, font_size="12sp")

        ctrl_box.add_widget(btn_all)
        ctrl_box.add_widget(btn_none)
        ctrl_box.add_widget(self.global_fmt_spinner)
        ctrl_box.add_widget(btn_apply)
        ctrl_box.add_widget(self.count_lbl)
        root_box.add_widget(ctrl_box)

        scroll = ScrollView(do_scroll_x=False, do_scroll_y=True)
        self.items_container = BoxLayout(
            orientation="vertical",
            size_hint_y=None,
            spacing=dp(8),
            padding=[0, dp(2), 0, dp(2)],
        )
        self.items_container.bind(minimum_height=self.items_container.setter("height"))
        scroll.add_widget(self.items_container)
        root_box.add_widget(scroll)

        self.progress = ProgressBar(max=100, value=0, size_hint_y=None, height=dp(18))
        root_box.add_widget(self.progress)

        self.status_lbl = Label(
            text="Ready — Paste a video or playlist link above.",
            size_hint_y=None,
            height=dp(26),
            font_size="12sp",
            halign="left",
            valign="middle",
        )
        self.status_lbl.bind(size=lambda inst, val: setattr(inst, "text_size", val))
        root_box.add_widget(self.status_lbl)

        self.download_btn = Button(
            text="Download Selected",
            size_hint_y=None,
            height=dp(46),
            font_size="14sp",
            bold=True,
        )
        self.download_btn.bind(on_release=lambda *_: self.start_batch_download())
        root_box.add_widget(self.download_btn)

        self.downloader_tab.add_widget(root_box)

    def _build_history_ui(self):
        hist_root = BoxLayout(orientation="vertical", padding=dp(10), spacing=dp(8))

        top_bar = BoxLayout(orientation="horizontal", size_hint_y=None, height=dp(40), spacing=dp(6))
        self.hist_count_lbl = Label(
            text="Total Downloads: 0",
            size_hint_x=0.45,
            font_size="12sp",
            halign="left",
            valign="middle",
        )
        self.hist_count_lbl.bind(size=lambda inst, val: setattr(inst, "text_size", val))

        clear_btn = Button(text="Clear History", size_hint_x=0.55, font_size="12sp")
        clear_btn.bind(on_release=lambda *_: self.clear_history())

        top_bar.add_widget(self.hist_count_lbl)
        top_bar.add_widget(clear_btn)
        hist_root.add_widget(top_bar)

        hist_scroll = ScrollView(do_scroll_x=False, do_scroll_y=True)
        self.history_container = BoxLayout(
            orientation="vertical",
            size_hint_y=None,
            spacing=dp(8),
            padding=[0, dp(2), 0, dp(2)],
        )
        self.history_container.bind(minimum_height=self.history_container.setter("height"))
        hist_scroll.add_widget(self.history_container)
        hist_root.add_widget(hist_scroll)

        self.history_tab.add_widget(hist_root)

    def _load_history(self):
        if os.path.exists(self.history_file):
            try:
                with open(self.history_file, "r", encoding="utf-8") as f:
                    return json.load(f)
            except Exception:
                return []
        return []

    def _save_history(self):
        try:
            with open(self.history_file, "w", encoding="utf-8") as f:
                json.dump(self.history_data, f, ensure_ascii=False, indent=2)
        except Exception:
            pass

    def _add_history_entry(self, title, fmt, url, folder):
        entry = {
            "date": datetime.now().strftime("%Y-%m-%d %H:%M"),
            "title": title,
            "format": fmt,
            "url": url,
            "folder": folder,
        }
        self.history_data.insert(0, entry)
        self._save_history()
        self._refresh_history_list()

    def _refresh_history_list(self):
        self.history_container.clear_widgets()
        self.hist_count_lbl.text = f"Total Downloads: {len(self.history_data)}"

        for entry in self.history_data:
            card = BoxLayout(
                orientation="vertical",
                size_hint_y=None,
                height=dp(86),
                padding=dp(8),
                spacing=dp(4),
            )
            with card.canvas.before:
                Color(0.16, 0.16, 0.24, 1)
                rect = Rectangle(pos=card.pos, size=card.size)
            card.bind(
                pos=lambda inst, val, r=rect: setattr(r, "pos", val),
                size=lambda inst, val, r=rect: setattr(r, "size", val),
            )

            title_lbl = Label(
                text=f"{entry.get('title', 'Untitled')}",
                font_size="13sp",
                bold=True,
                halign="left",
                valign="middle",
                shorten=True,
                shorten_from="right",
            )
            title_lbl.bind(size=lambda inst, val: setattr(inst, "text_size", val))

            meta_row = BoxLayout(orientation="horizontal", size_hint_y=None, height=dp(28), spacing=dp(6))
            meta_lbl = Label(
                text=f"[{entry.get('format', 'MP4')}] {entry.get('date', '')}",
                font_size="11sp",
                halign="left",
                valign="middle",
            )
            meta_lbl.bind(size=lambda inst, val: setattr(inst, "text_size", val))

            copy_btn = Button(text="Copy Link", size_hint_x=None, width=dp(86), font_size="11sp")
            link_val = entry.get("url", "")
            copy_btn.bind(on_release=lambda *_, u=link_val: self._copy_link(u))

            meta_row.add_widget(meta_lbl)
            meta_row.add_widget(copy_btn)

            card.add_widget(title_lbl)
            card.add_widget(meta_row)
            self.history_container.add_widget(card)

    def _copy_link(self, url):
        if url:
            Clipboard.copy(url)
            show_alert("Copied", "Link copied to clipboard.")

    def clear_history(self):
        self.history_data.clear()
        self._save_history()
        self._refresh_history_list()

    def paste_and_fetch(self):
        pasted = (Clipboard.paste() or "").strip()
        if not pasted.startswith(("http://", "https://")):
            show_alert("Invalid Link", "Clipboard mein valid video/playlist link nahi mila.")
            return
        self.url_input.text = pasted
        self.start_fetch()

    def set_all_selected(self, state):
        for it in self.items:
            it["checkbox"].active = state

    def apply_format_to_selected(self):
        chosen = self.global_fmt_spinner.text
        for it in self.items:
            if it["checkbox"].active:
                it["spinner"].text = chosen

    def start_fetch(self):
        url = self.url_input.text.strip()
        if not url.startswith(("http://", "https://")):
            show_alert("Valid Link Required", "Barah-e-karam sahi video ya playlist URL likhein.")
            return

        self.items_container.clear_widgets()
        self.items.clear()
        self.count_lbl.text = "0 items"
        self.fetch_btn.disabled = True
        self.download_btn.disabled = True
        self.status_lbl.text = "Fetching video/playlist details..."

        threading.Thread(target=self._fetch_worker, args=(url,), daemon=True).start()

    def _fetch_worker(self, url):
        ydl_opts = {
            "quiet": True,
            "no_warnings": True,
            "extract_flat": "in_playlist",
            "remote_components": ["ejs:github"],
        }
        try:
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(url, download=False)

            entries = info.get("entries") if isinstance(info, dict) and "entries" in info else [info]
            parsed = []
            for entry in entries:
                if not entry:
                    continue
                vid_id = entry.get("id")
                web_url = entry.get("webpage_url") or entry.get("url") or url
                if web_url and not web_url.startswith("http"):
                    web_url = f"https://www.youtube.com/watch?v={vid_id or web_url}"

                thumbs = entry.get("thumbnails") or []
                thumb_url = entry.get("thumbnail") or (thumbs[-1].get("url") if thumbs else None)

                parsed.append({
                    "title": entry.get("title") or "Untitled Video",
                    "url": web_url,
                    "duration": format_duration(entry.get("duration")),
                    "mp4_size": estimate_mp4_size(entry.get("formats")),
                    "thumbnail": thumb_url,
                })

            Clock.schedule_once(lambda dt, p=parsed: self._populate_items(p), 0)
        except Exception as e:
            Clock.schedule_once(lambda dt, err=str(e): self._fetch_error(err), 0)

    def _fetch_error(self, err):
        self.fetch_btn.disabled = False
        self.download_btn.disabled = False
        self.status_lbl.text = "Failed to fetch link info."
        show_alert("Fetch Error", err[:240])

    def _populate_items(self, parsed):
        self.fetch_btn.disabled = False
        self.download_btn.disabled = False

        if not parsed:
            self.status_lbl.text = "No downloadable videos found."
            return

        self.count_lbl.text = f"{len(parsed)} items"
        self.status_lbl.text = "Select items & format, then tap Download Selected."

        for idx, data in enumerate(parsed, start=1):
            row = BoxLayout(
                orientation="horizontal",
                size_hint_y=None,
                height=dp(84),
                padding=dp(6),
                spacing=dp(6),
            )
            with row.canvas.before:
                Color(0.16, 0.16, 0.24, 1)
                rect = Rectangle(pos=row.pos, size=row.size)
            row.bind(
                pos=lambda inst, val, r=rect: setattr(r, "pos", val),
                size=lambda inst, val, r=rect: setattr(r, "size", val),
            )

            cb = CheckBox(active=True, size_hint_x=None, width=dp(36))
            thumb_img = KivyImage(size_hint_x=None, width=dp(88))

            info_col = BoxLayout(orientation="vertical", spacing=dp(2))
            title_lbl = Label(
                text=f"{idx}. {data['title']}",
                font_size="12sp",
                bold=True,
                halign="left",
                valign="middle",
                shorten=True,
                shorten_from="right",
            )
            title_lbl.bind(size=lambda inst, val: setattr(inst, "text_size", val))

            meta_lbl = Label(
                text=f"Len: {data['duration']} | {data['mp4_size']}",
                font_size="11sp",
                halign="left",
                valign="middle",
            )
            meta_lbl.bind(size=lambda inst, val: setattr(inst, "text_size", val))

            info_col.add_widget(title_lbl)
            info_col.add_widget(meta_lbl)

            spinner = Spinner(
                text="MP4",
                values=FORMAT_OPTIONS,
                size_hint_x=None,
                width=dp(96),
                font_size="12sp",
            )

            row.add_widget(cb)
            row.add_widget(thumb_img)
            row.add_widget(info_col)
            row.add_widget(spinner)

            self.items_container.add_widget(row)
            self.items.append({
                "checkbox": cb,
                "spinner": spinner,
                "data": data,
                "thumb_widget": thumb_img,
            })

            if data.get("thumbnail"):
                threading.Thread(
                    target=self._load_thumb,
                    args=(data["thumbnail"], thumb_img),
                    daemon=True,
                ).start()

    def _load_thumb(self, url, img_widget):
        try:
            with urlopen(url, timeout=6) as resp:
                raw = resp.read()
            ext = "jpg" if "jpeg" in url.lower() or "jpg" in url.lower() else "png"
            core_img = CoreImage(raw, ext=ext)
            Clock.schedule_once(lambda dt, tex=core_img.texture, w=img_widget: setattr(w, "texture", tex), 0)
        except Exception:
            pass

    def _build_ydl_opts(self, chosen_fmt):
        base = {
            "progress_hooks": [self._progress_hook],
            "noplaylist": True,
            "quiet": True,
            "no_warnings": True,
            "remote_components": ["ejs:github"],
        }
        if chosen_fmt == "MP3":
            base.update({
                "format": "bestaudio/best",
                "outtmpl": os.path.join(self.save_folder, "%(title).80s.%(ext)s"),
            })
        elif chosen_fmt == "Only Audio":
            base.update({
                "format": "bestaudio/best",
                "outtmpl": os.path.join(self.save_folder, "%(title).80s.%(ext)s"),
            })
        elif chosen_fmt == "Only Video":
            base.update({
                "format": "bestvideo/best",
                "outtmpl": os.path.join(self.save_folder, "%(title).80s.%(ext)s"),
            })
        else:
            base.update({
                "format": "b[ext=mp4]/b/best",
                "outtmpl": os.path.join(self.save_folder, "%(title).80s.%(ext)s"),
            })
        return base

    def _progress_hook(self, d):
        if d.get("status") == "downloading":
            total = d.get("total_bytes") or d.get("total_bytes_estimate")
            downloaded = d.get("downloaded_bytes", 0)
            if total:
                pct = (downloaded / total) * 100
                Clock.schedule_once(lambda dt, p=pct: setattr(self.progress, "value", p), 0)

    def start_batch_download(self):
        selected = [it for it in self.items if it["checkbox"].active]
        if not selected:
            show_alert("Nothing Selected", "Kam az kam aik item select karein.")
            return

        self.download_btn.disabled = True
        self.fetch_btn.disabled = True
        threading.Thread(target=self._batch_worker, args=(selected,), daemon=True).start()

    def _batch_worker(self, selected):
        total = len(selected)
        succeeded = 0
        failed = []

        for idx, item in enumerate(selected, start=1):
            title = item["data"]["title"]
            url = item["data"]["url"]
            fmt = item["spinner"].text

            Clock.schedule_once(lambda dt: setattr(self.progress, "value", 0), 0)
            Clock.schedule_once(
                lambda dt, i=idx, n=total, t=title, f=fmt: setattr(
                    self.status_lbl, "text", f"[{i}/{n}] Downloading ({f}): {t[:42]}..."
                ),
                0,
            )

            try:
                opts = self._build_ydl_opts(fmt)
                with yt_dlp.YoutubeDL(opts) as ydl:
                    ydl.download([url])
                succeeded += 1
                Clock.schedule_once(
                    lambda dt, t=title[:120], f=fmt, u=url, fld=self.save_folder: self._add_history_entry(t, f, u, fld),
                    0,
                )
            except Exception as e:
                failed.append(f"{title[:30]} ({e})")

        Clock.schedule_once(lambda dt, s=succeeded, fl=failed: self._batch_complete(s, fl), 0)

    def _batch_complete(self, succeeded, failed):
        self.download_btn.disabled = False
        self.fetch_btn.disabled = False
        self.progress.value = 100 if succeeded else 0

        msg = f"Completed: {succeeded} file(s) saved in:\n{self.save_folder}"
        if failed:
            msg += "\n\nFailed:\n" + "\n".join(failed[:3])
            self.status_lbl.text = f"Done with {len(failed)} error(s). Saved: {succeeded}"
            show_alert("Finished with Errors", msg)
        else:
            self.status_lbl.text = f"All {succeeded} file(s) downloaded!"
            show_alert("Complete", msg)


class SmartMediaMobileApp(App):
    def build(self):
        self.title = "Smart Media Downloader"
        return MediaDownloaderRoot()


if __name__ == "__main__":
    SmartMediaMobileApp().run()
