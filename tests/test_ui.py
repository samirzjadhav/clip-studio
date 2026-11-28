"""Opens the real window and the real card menu, so a menu can never ship without having been opened once."""
import os

import pytest

os.environ["QT_QPA_PLATFORM"] = "offscreen"
from PySide6.QtCore import QPoint
from PySide6.QtWidgets import QApplication, QMessageBox

from clipstudio.db import Library
from clipstudio.settings import Settings
from clipstudio.ui.app import MainWindow


@pytest.fixture
def window(tmp_path, monkeypatch):
    monkeypatch.setenv("CLIPSTUDIO_DATA", str(tmp_path))
    monkeypatch.setattr("clipstudio.ui.app.fx_trash", lambda path: False)       # tests never fill the Recycle Bin
    monkeypatch.setattr("clipstudio.ui.review.to_trash", lambda path: False)
    app = QApplication.instance() or QApplication([])
    library = Library(str(tmp_path / "lib.db"))
    w = MainWindow(library=library, settings=Settings(str(tmp_path / "s.json")), use_obs=False)
    w.jobs.add = lambda job, target: None       # these tests look at menus, not real jobs
    yield w
    w.close()
    library.close()
    app.processEvents()


def open_menu(window, sid, monkeypatch):
    seen = []
    window.streams.show_menu = lambda menu, pos: seen.extend((a.text(), a.isEnabled()) for a in menu.actions())
    window.streams.refresh()
    window.streams.cards[sid].menu.emit(QPoint(0, 0))
    return dict(seen)


def test_menu_opens_on_a_failed_stream(window, monkeypatch):
    sid = window.library.add_session("s", "", url="https://x")
    window.library.update_session(sid, status="failed", error="no")
    assert open_menu(window, sid, monkeypatch) == {"Try again": True, "Add chat file": True, "Remove from list": True}


def test_menu_says_analyze_again_once_clips_exist(window, monkeypatch):
    sid = window.library.add_session("s", "v.mp4")
    window.library.update_session(sid, status="ready")
    window.library.replace_clips(sid, [{"start": 0.0, "end": 5.0, "peak": 2.0, "score": 1.0, "reasons": ["r"]}])
    assert "Analyze again" in open_menu(window, sid, monkeypatch)


@pytest.mark.parametrize("status", ["analyzing", "fetching"])
def test_a_busy_stream_cannot_be_started_twice_or_removed(window, monkeypatch, status):
    sid = window.library.add_session("s", "v.mp4")
    window.library.update_session(sid, status=status)
    assert not any(open_menu(window, sid, monkeypatch).values())


def test_a_second_job_on_the_same_stream_leaves_it_alone(window):
    sid = window.library.add_session("s", "v.mp4")
    window.library.update_session(sid, status="analyzing")
    window.on_job_done("analyze", sid, {"busy": True})
    assert window.library.session(sid)["status"] == "analyzing"


@pytest.mark.parametrize("status", ["analyzing", "fetching"])
def test_an_analysis_cut_short_by_closing_is_cancelled_not_resumed(window, status):
    """The app was closed or the PC shut down mid-analysis: the next launch must not start it again by itself."""
    sid = window.library.add_session("s", "v.mp4")
    window.library.update_session(sid, status=status)
    started = []
    window.jobs.add = lambda job, target: started.append((job, target))
    window.recover_interrupted()
    assert started == []
    assert window.library.session(sid)["status"] == "stopped"
    assert "closed" in window.library.session(sid)["error"]


def test_closing_mid_analysis_says_why_it_stopped(window):
    sid = window.library.add_session("s", "v.mp4")
    window.library.update_session(sid, status="analyzing")
    window.closing = True
    window.on_job_done("analyze", sid, {"cancelled": True})
    assert window.library.session(sid)["status"] == "stopped"
    assert "closed" in window.library.session(sid)["error"]


def test_the_pause_button_turns_into_resume(window):
    pipe = window.streams.pipeline
    pipe.set_paused(True)
    assert pipe.pause_button.text() == "Resume" and pipe.paused
    pipe.set_paused(False)
    assert pipe.pause_button.text() == "Pause" and not pipe.paused


def test_the_preview_scales_each_frame_once_not_on_every_repaint(window):
    from PySide6.QtCore import QRectF
    from PySide6.QtGui import QImage
    phone = window.review.phone
    phone.frame = QImage(1920, 1080, QImage.Format.Format_RGB32)
    phone.serial += 1
    phone.source_size = (1920, 1080)
    phone.facecam = (1440, 0, 480, 270)
    s = QRectF(0, 0, 270, 480)
    phone.prepare(s)
    tiny, cam = phone.tiny, phone.cam_image
    assert tiny.size().width() == 48 and not cam.isNull()
    phone.prepare(s)
    assert phone.tiny is tiny and phone.cam_image is cam      # same frame, same size: nothing is scaled again
    phone.serial += 1
    phone.prepare(s)
    assert phone.tiny is not tiny                                # a new frame is


def test_review_shows_zooms_hook_and_search(window):
    from PySide6.QtCore import QRectF
    from PySide6.QtGui import QImage, QPainter
    sid = window.library.add_session("s", "missing.mp4")
    window.library.update_session(sid, status="ready")
    words = [{"w": "अरे", "s": 3.0, "e": 3.3}, {"w": "भाई", "s": 3.4, "e": 3.8}]
    window.library.replace_clips(sid, [
        {"start": 0.0, "end": 10.0, "peak": 4.0, "score": 5.0, "reasons": ["r"], "title": "Double kill",
         "words": words, "events": [{"t": 4.0, "kind": "kill"}, {"t": 5.0, "kind": "kill"}, {"t": 6.0, "kind": "laugh"}]},
        {"start": 20.0, "end": 30.0, "peak": 24.0, "score": 4.0, "reasons": ["r"], "title": "Quiet", "words": []}])
    review = window.review
    review.open(sid)
    review.select(0)
    assert "2 kills" in review.zoom_note.text() and review.zoom.isChecked()
    assert list(review.phone.zooms) == ["game"]             # no webcam marked, so the laugh does not zoom

    review.hook_box.setText("Bhai ye kya tha")
    review.hook_done()
    first = review.clip["id"]
    assert window.library.clip(first)["edit"]["hook"] == "Bhai ye kya tha"
    assert review.phone.hook == ["Bhai ye kya tha"]
    review.hook_box.setText("typed but not saved")
    review.select(1)                                         # leaving a clip keeps what was typed, on that clip
    assert window.library.clip(first)["edit"]["hook"] == "typed but not saved"
    assert review.hook_box.text() == "" and review.clip["id"] != first

    review.zoom.setChecked(False)
    assert window.library.clip(review.clip["id"])["edit"]["zoom"] is False

    review.search.setText("bhai")
    assert [c.isVisibleTo(review) for c in review.cards] == [True, False]
    review.search.setText("")
    assert all(c.isVisibleTo(review) for c in review.cards)

    review.select(0)
    phone = review.phone
    phone.frame = QImage(1920, 1080, QImage.Format.Format_RGB32)
    phone.serial += 1
    phone.source_size = (1920, 1080)
    image = QImage(270, 480, QImage.Format.Format_ARGB32)
    for layout in ("blur", "crop", "stack"):
        phone.layout_name = layout
        phone.facecam = (1440, 0, 480, 270) if layout == "stack" else None
        phone.zooms = {"game": [(3.0, 5.0)], "cam": [(3.0, 5.0)]}
        phone.set_time(4.0, 1.0)                              # zoomed, and inside the hook's seconds
        p = QPainter(image)
        phone.draw_video(p, QRectF(0, 0, 270, 480))
        phone.draw_hook(p, QRectF(0, 0, 270, 480))
        p.end()


def test_review_picks_a_game_and_teaches_kills(window, tmp_path):
    from clipstudio import teach
    sid = window.library.add_session("BGMI rush", "missing.mp4")
    window.library.update_session(sid, status="ready", report='{"reader": "", "why": "Top bar not found", '
                                                              '"layout": "vertical"}')
    window.library.replace_clips(sid, [{"start": 0.0, "end": 10.0, "peak": 4.0, "score": 5.0, "reasons": ["r"],
                                        "events": [{"t": 3.0, "kind": "kill"}, {"t": 5.0, "kind": "kill"}]}])
    review = window.review
    review.open(sid)
    assert "Top bar not found" in review.reader_line.text() and "vertical" in review.reader_line.text()
    assert not review.find_button.isEnabled()                       # no game chosen yet
    review.game_box.setCurrentIndex(review.game_box.findData("bgmi"))
    assert window.library.session(sid)["game"] == "BGMI"
    review.mark_kill()
    review.player.position = lambda: 9000
    review.mark_kill()
    assert len(teach.examples("bgmi")) == 2 and review.find_button.isEnabled()
    asked = []
    review.find_kills.connect(asked.append)
    review.find_every_kill()
    assert asked == [sid]
    assert [label for _, label in review.phone.tally] == ["KILL", "DOUBLE KILL"]


def test_settings_wait_in_the_save_bar_until_saved(window):
    page = window.settings_page
    assert not page.dirty() and page.bar.shown == 0
    page.game.set("bgmi")
    page.game.changed.emit("bgmi")
    page.length.setValue(30)
    assert page.dirty()
    page.discard()
    assert not page.dirty() and page.game.value() == "" and page.length.value() == 45
    page.game.set("valorant")
    page.game.changed.emit("valorant")
    page.save()
    assert window.settings.get("game") == "valorant" and not page.dirty()


def test_settings_search_and_side_menu(window):
    page = window.settings_page
    page.search.setText("webSocket")
    shown = [c.title for c in page.cards if not c.isHidden()]
    assert shown == ["OBS or Zunimi Studio, and live chat"]
    assert page.nav.hidden == {i for i, c in enumerate(page.cards) if c.title != "OBS or Zunimi Studio, and live chat"}
    page.search.setText("zunimi")
    assert [c.title for c in page.cards if not c.isHidden()] == ["OBS or Zunimi Studio, and live chat"]
    page.search.setText("zzzz nothing")
    assert not page.nothing.isHidden()
    page.search.setText("")
    assert all(not c.isHidden() for c in page.cards)
    page.jump(3)
    assert page.nav.index == 3


def test_buttons_spin_while_busy_and_confirm_when_done(window):
    from clipstudio.ui.fx import Button
    b = Button("Save", "check", primary=True)
    clicked = []
    b.clicked.connect(lambda: clicked.append(1))
    b.set_busy(True)
    b.click()                       # a programmatic click still works; mouse clicks are what busy blocks
    assert b.busy
    b.done("Saved", 10)
    assert not b.busy and b.text() == "Saved" and b.icon_name == "check"
    b.undone()
    assert b.text() == "Save" and b.icon_name == "check"
    assert level_words() == ["Never", "Less", "Normal", "More", "Most"]


def level_words():
    from clipstudio.ui.settings_page import level_text
    return [level_text(v) for v in (0, 50, 100, 150, 200)]


def ready_stream(window, tmp_path, clips=3):
    source = tmp_path / "rec.mp4"
    source.write_bytes(b"x" * 10)
    sid = window.library.add_session("s", str(source))
    window.library.update_session(sid, status="ready")
    window.library.replace_clips(sid, [{"start": i * 20.0, "end": i * 20.0 + 10, "peak": i * 20.0 + 4, "score": 5.0 - i,
                                        "reasons": ["r"]} for i in range(clips)])
    return sid, source


def test_background_captions_never_look_like_the_analysis_starting_again(window, tmp_path):
    sid, _ = ready_stream(window, tmp_path)
    pipe = window.streams.pipeline
    window.jobs.current = ("analyze", sid)
    window.on_progress("Making previews", .5, "")
    window.library.update_clip(window.library.clips(sid)[0]["id"], captioned="0")
    window.on_job_done("analyze", sid, {"done": True})
    assert pipe.complete and pipe.stage == "Analysis complete" and pipe.button.isHidden()
    window.jobs.current = ("captions", sid)
    window.on_progress("Captioning more clips", .1, "1 of 3")
    assert pipe.complete and pipe.stage == "Analysis complete"      # the panel is untouched
    window.jobs.current = ("analyze", sid)
    window.on_progress("Reading the game", .2, "")                 # a stage mid-analysis never resets to Download
    assert not pipe.complete and pipe.stage == "Reading the game" and not pipe.button.isHidden()


def test_all_clips_changes_every_clip_and_undoes_in_one_step(window, tmp_path):
    sid, _ = ready_stream(window, tmp_path)
    review = window.review
    review.open(sid)
    review.scope.set("all")
    review.set_edit(gain_db=4.0, zoom=False)
    review.layout_changed("crop")
    assert all(c["edit"]["gain_db"] == 4.0 and not c["edit"]["zoom"] and c["layout"] == "crop"
               for c in window.library.clips(sid))
    review.set_edit(cuts=[[1.0, 2.0]])          # cuts are each clip's own, even in All clips
    assert sum(bool(c["edit"].get("cuts")) for c in window.library.clips(sid)) == 1
    review.undo()
    review.undo()
    assert all(c["layout"] != "crop" for c in window.library.clips(sid))
    review.scope.set("one")
    review.set_edit(fade_in=1.0)
    assert sum(c["edit"].get("fade_in") == 1.0 for c in window.library.clips(sid)) == 1


def test_removing_a_clip_deletes_its_export(window, tmp_path):
    sid, _ = ready_stream(window, tmp_path)
    video = tmp_path / "clip.mp4"
    video.write_bytes(b"v")
    (tmp_path / "clip.txt").write_text("title")
    first = window.library.clips(sid)[0]
    window.library.update_clip(first["id"], state="exported", exported=str(video))
    review = window.review
    review.open(sid)
    review.ask = lambda text: QMessageBox.StandardButton.Yes
    review.select(next(i for i, c in enumerate(review.cards) if c.clip["id"] == first["id"]))
    review.remove_clip()
    assert window.library.clip(first["id"]) is None and len(review.cards) == 2
    assert not video.exists() and not (tmp_path / "clip.txt").exists()
    assert [c["rank"] for c in window.library.clips(sid)] == [1, 2]


def test_removing_a_stream_deletes_its_recording_and_exports(window, tmp_path):
    from clipstudio.paths import session_thumb, signals_file
    sid, source = ready_stream(window, tmp_path)
    video = tmp_path / "clip.mp4"
    video.write_bytes(b"v")
    window.library.update_clip(window.library.clips(sid)[0]["id"], state="exported", exported=str(video))
    open(session_thumb(sid), "wb").close()
    open(signals_file(sid), "wb").close()
    twin = window.library.add_session("same file", str(source))    # a second entry for the same recording
    asked = []
    window.streams.ask = lambda text: asked.append(text) or QMessageBox.StandardButton.Yes
    window.streams.refresh()
    window.streams.remove(twin)
    assert source.exists()                      # still used by the other entry
    window.streams.remove(sid)
    assert "Recycle Bin" in asked[-1] and "1 exported clip" in asked[-1]
    assert window.library.session(sid) is None
    assert not source.exists() and not video.exists()
    assert not os.path.exists(session_thumb(sid)) and not os.path.exists(signals_file(sid))


def test_saying_no_keeps_the_stream_and_its_files(window, tmp_path):
    sid, source = ready_stream(window, tmp_path)
    window.streams.ask = lambda text: QMessageBox.StandardButton.No
    window.streams.remove(sid)
    assert window.library.session(sid) is not None and source.exists()


# ---- window modes, F11, Esc and the tray
def key(code):
    from PySide6.QtCore import QEvent, Qt
    from PySide6.QtGui import QKeyEvent
    return QKeyEvent(QEvent.Type.KeyPress, code, Qt.KeyboardModifier.NoModifier)


def test_window_modes_switch_and_are_saved(window):
    from PySide6.QtCore import Qt
    window.modes.show()
    assert window.modes.current == "windowed"
    window.modes.set_mode("borderless")
    assert window.windowFlags() & Qt.WindowType.FramelessWindowHint and window.settings.get("window_mode") == "borderless"
    assert window.settings_page.window_mode.currentData() == "borderless"
    window.modes.set_mode("fullscreen")
    assert window.isFullScreen()
    window.modes.set_mode("windowed")
    assert not window.isFullScreen() and not window.windowFlags() & Qt.WindowType.FramelessWindowHint
    window.modes.set_mode("nonsense")
    assert window.settings.get("window_mode") == "windowed"


def test_f11_and_esc_leave_fullscreen_without_saving_it(window):
    from PySide6.QtCore import Qt
    window.modes.show()
    window.keyPressEvent(key(Qt.Key.Key_F11))
    assert window.modes.current == "fullscreen" and window.settings.get("window_mode") == "windowed"
    window.keyPressEvent(key(Qt.Key.Key_Escape))
    assert window.modes.current == "windowed" and window.isVisible()


def test_close_and_esc_go_to_the_tray_when_there_is_one(window, monkeypatch):
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QCloseEvent
    window.modes.show()
    monkeypatch.setattr(window.modes, "tray_ready", lambda: True)
    event = QCloseEvent()
    window.closeEvent(event)
    assert not event.isAccepted() and not window.isVisible() and not window.closing
    assert window.settings.get("tray_hint_shown")
    window.modes.show_again()
    # Esc asks first; closing the question (Cancel, the default) keeps the window
    from PySide6.QtWidgets import QMessageBox
    monkeypatch.setattr(QMessageBox, "exec", lambda self: 0)
    window.keyPressEvent(key(Qt.Key.Key_Escape))
    assert window.isVisible()
    window.settings.set("esc_ask", False)
    window.keyPressEvent(key(Qt.Key.Key_Escape))
    assert not window.isVisible()
    window.settings.set("esc_to_tray", False)
    window.modes.show_again()
    window.keyPressEvent(key(Qt.Key.Key_Escape))
    assert window.isVisible()


def test_quitting_while_busy_asks_first(window, monkeypatch):
    from PySide6.QtGui import QCloseEvent
    window.settings.set("close_to_tray", False)
    monkeypatch.setattr(window.jobs, "busy", lambda: True)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.No)
    event = QCloseEvent()
    window.closeEvent(event)
    assert not event.isAccepted() and not window.closing
    monkeypatch.setattr(window.jobs, "busy", lambda: False)


def test_window_size_is_remembered(window):
    window.modes.show()
    window.resize(900, 640)
    window.modes.remember()
    assert window.settings.get("window_geometry")


def test_a_hidden_page_does_not_stop_the_window_getting_smaller(window):
    from PySide6.QtWidgets import QApplication
    window.modes.show()
    QApplication.instance().processEvents()
    screen = window.screen().availableGeometry()
    # The long-video page is not showing. Its size must not pin the streams window.
    assert window.minimumWidth() < 2000
    assert window.minimumHeight() < screen.height()
    window.modes.current = "windowed"
    window.resize(window.minimumWidth(), screen.height() + 400)
    window.move(screen.x() + 10, screen.y())
    window.modes.fit_on_screen()
    frame = window.frameGeometry()
    assert frame.bottom() <= screen.bottom() and frame.top() >= screen.top()


def test_export_all_takes_every_clip_the_filter_shows(window, tmp_path):
    sid, _ = ready_stream(window, tmp_path, clips=4)
    ids = [c["id"] for c in window.library.clips(sid)]
    window.library.update_clip(ids[0], tags='["funny"]')
    window.library.update_clip(ids[1], tags='["funny", "hype"]')
    window.library.update_clip(ids[2], tags='["kills"]')
    window.library.update_clip(ids[3], tags='["funny"]', state="skipped")
    sent = []
    window.export_clip = lambda cid: None
    review = window.review
    review.export.connect(sent.append)
    review.open(sid)
    review.filter_box.set("funny")
    review.apply_filter()
    review.update_kept()
    assert review.export_kept.text() == "Export all funny (2)" and review.export_kept.isEnabled()
    review.export_all()
    assert sorted(sent) == sorted(ids[:2])           # no kill clip, no skipped clip, nothing has to be kept first
    assert review.export_kept.text() == "Export all funny (0)" and not review.export_kept.isEnabled()
    review.export_finished(ids[0], True)
    review.filter_box.set("kills")
    review.apply_filter()
    review.update_kept()
    assert review.export_kept.text() == "Export all kills (1)"


def test_the_webcam_box_carries_over_to_the_next_stream_of_the_same_size(window, tmp_path, monkeypatch):
    monkeypatch.setattr("clipstudio.ui.review.media.probe", lambda path: {"width": 1920, "height": 1080, "fps": 30,
                                                                          "audio_tracks": 1, "duration": 60})
    window.settings.set("last_facecam", {"box": "1400,780,480,270", "size": [1920, 1080]})
    sid, _ = ready_stream(window, tmp_path)
    window.review.open(sid)
    assert window.library.session(sid)["facecam"] == "1400,780,480,270"
    assert window.review.facecam() == (1400, 780, 480, 270)
    window.library.update_session(sid, facecam="none")          # "I have no webcam" sticks
    window.review.open(sid)
    assert window.library.session(sid)["facecam"] == "none"


def test_choosing_webcam_and_game_without_a_webcam_opens_the_marker(window, tmp_path, monkeypatch):
    monkeypatch.setattr("clipstudio.ui.review.media.probe", lambda path: {"width": 1920, "height": 1080, "fps": 30,
                                                                          "audio_tracks": 1, "duration": 60})
    sid, _ = ready_stream(window, tmp_path)
    review = window.review
    said = []
    review.say.connect(lambda text, kind: said.append(text))
    review.open(sid)
    assert any("Mark webcam" in text for text in said)          # a wide stream with no webcam says how to stack
    opened = []

    def mark():
        opened.append(True)
        window.library.update_session(sid, facecam="1400,780,480,270")
    review.pick_facecam = mark
    review.layout_changed("stack")
    assert opened and review.facecam() == (1400, 780, 480, 270)
    assert window.library.clip(review.clip["id"])["layout"] == "stack"


def test_the_webcam_box_is_still_read_after_the_dialog_closes(window, tmp_path):
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtGui import QImage, QMouseEvent
    from clipstudio.ui.facecam import FacecamDialog
    image = tmp_path / "frame.png"
    blank = QImage(1920, 1080, QImage.Format.Format_RGB32)
    blank.fill(0)
    blank.save(str(image))
    dialog = FacecamDialog(str(image), (1920, 1080))
    dialog.show()
    pic = dialog.picture
    for kind, at in ((QMouseEvent.Type.MouseButtonPress, (700, 390)), (QMouseEvent.Type.MouseMove, (940, 525))):
        pic.event(QMouseEvent(kind, QPointF(*at), QPointF(*at), Qt.MouseButton.LeftButton,
                              Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier))
    dialog.accept()                 # closed: the band now reports itself hidden, the box must survive
    x, y, w, h = (int(v) for v in dialog.value().split(","))
    assert (x, y) == (1400, 780) and abs(w - 480) <= 2 and abs(h - 270) <= 2


def test_the_webcam_dialog_shows_the_saved_box_and_can_find_one(window, tmp_path):
    from PySide6.QtGui import QImage
    from clipstudio.ui.facecam import FacecamDialog
    image = tmp_path / "frame.png"
    blank = QImage(1920, 1080, QImage.Format.Format_RGB32)
    blank.fill(0)
    blank.save(str(image))
    dialog = FacecamDialog(str(image), (1920, 1080), box=(4, 462, 404, 296), finder=lambda: (20, 486, 358, 230))
    x, y, w, h = (int(v) for v in dialog.value().split(","))
    assert abs(x - 4) <= 2 and abs(y - 462) <= 2 and abs(w - 404) <= 2 and abs(h - 296) <= 2
    dialog.find()
    x, y, w, h = (int(v) for v in dialog.value().split(","))
    assert abs(x - 20) <= 2 and abs(y - 486) <= 2 and abs(w - 358) <= 2 and abs(h - 230) <= 2


def test_the_webcam_box_can_be_moved_and_resized_and_a_click_outside_keeps_it(window, tmp_path):
    from PySide6.QtCore import QPointF, QRect, Qt
    from PySide6.QtGui import QImage, QMouseEvent
    from clipstudio.ui.facecam import FacecamDialog
    image = tmp_path / "frame.png"
    blank = QImage(1920, 1080, QImage.Format.Format_RGB32)
    blank.fill(0)
    blank.save(str(image))
    dialog = FacecamDialog(str(image), (1920, 1080), box=(0, 480, 384, 260))
    pic = dialog.picture

    def drag(a, b):
        for kind, at, buttons in ((QMouseEvent.Type.MouseButtonPress, a, Qt.MouseButton.LeftButton),
                                  (QMouseEvent.Type.MouseMove, b, Qt.MouseButton.LeftButton),
                                  (QMouseEvent.Type.MouseButtonRelease, b, Qt.MouseButton.NoButton)):
            pic.event(QMouseEvent(kind, QPointF(*at), QPointF(*at), Qt.MouseButton.LeftButton, buttons,
                                  Qt.KeyboardModifier.NoModifier))
    assert pic.box == QRect(0, 240, 192, 130)
    drag((96, 300), (106, 280))                          # inside: moves it
    assert (pic.box.x(), pic.box.y(), pic.box.width(), pic.box.height()) == (10, 220, 192, 130)
    drag((pic.box.right(), pic.box.bottom()), (pic.box.right() + 20, pic.box.bottom() + 10))    # the corner: resizes
    assert (pic.box.x(), pic.box.y(), pic.box.width(), pic.box.height()) == (10, 220, 212, 140)
    drag((700, 100), (701, 100))                         # a click outside: the box stays
    assert pic.box.width() == 212


def test_adjusting_a_found_box_moves_every_webcam_spot():
    from clipstudio import facefind
    main, timeline = facefind.adjusted([(1.0, (12, 409, 384, 260)), (9.0, (0, 480, 384, 260))], (0, 480, 384, 260),
                                       (12, 409, 384, 260), (20, 400, 390, 270), (1920, 1080))
    assert main == (8, 471, 390, 270)
    assert timeline == [(1.0, (20, 400, 390, 270)), (9.0, (8, 471, 390, 270))]


def test_caption_again_redoes_one_clip_or_the_whole_stream(window, tmp_path):
    from PySide6.QtWidgets import QMessageBox
    sid, _ = ready_stream(window, tmp_path)
    queued = []
    window.jobs.add = lambda job, target: queued.append((job, target))
    review = window.review
    review.open(sid)
    asked = []
    review.ask = lambda text: asked.append(text) or QMessageBox.StandardButton.Yes
    review.recaption_clips()
    assert [c["captioned"] for c in window.library.clips(sid)].count("again") == 1
    assert queued == [("captions", sid)] and "this clip" in asked[0]
    review.scope.set("all")
    review.recaption_clips()
    assert all(c["captioned"] == "again" for c in window.library.clips(sid))
    assert "all 3 clips" in asked[1]
    review.ask = lambda text: QMessageBox.StandardButton.No           # saying no changes nothing
    for c in window.library.clips(sid):
        window.library.update_clip(c["id"], captioned="1")
    review.recaption_clips()
    assert all(c["captioned"] == "1" for c in window.library.clips(sid))


def test_new_captions_are_never_overwritten_by_the_old_text_in_the_box(window, tmp_path):
    sid, _ = ready_stream(window, tmp_path)
    review = window.review
    first = window.library.clips(sid)[0]
    window.library.update_clip(first["id"], words=[{"w": "old", "s": first["start"] + 1, "e": first["start"] + 2}])
    review.open(sid)
    review.select(next(i for i, c in enumerate(review.cards) if c.clip["id"] == first["id"]))
    new = [{"w": "plant", "s": first["start"] + 1, "e": first["start"] + 1.4},
           {"w": "karo", "s": first["start"] + 1.4, "e": first["start"] + 1.9}]
    window.library.update_clip(first["id"], words=new)          # the background job writes AI captions
    review.reload()
    assert review.words.toPlainText() == "plant karo"
    review.select(1)                                            # moving on saves the box: it must not undo them
    assert window.library.clip(first["id"])["words"] == new
    review.select(next(i for i, c in enumerate(review.cards) if c.clip["id"] == first["id"]))
    review.words.setPlainText("plant karo bhai")                # what the user types is still saved
    review.save_words()
    assert [w["w"] for w in window.library.clip(first["id"])["words"]] == ["plant", "karo", "bhai"]


def test_the_long_video_section_shows_cuts_and_changes_them(window, tmp_path):
    from PySide6.QtCore import Qt
    from clipstudio import longform
    from clipstudio.editor import model
    from clipstudio.worker import longform_plan_file
    sid = window.library.add_session("Phantom Blade", "")
    asked = []
    window.long_page.plan.connect(lambda *a: asked.append(a))
    window.open_long(sid)
    assert window.stack.currentWidget() is window.long_page and asked == []     # no video: nothing to plan
    made = longform.plan(300, "souls", [(10, 40), (200, 230)], events=[{"t": 215.0, "kind": "death"}])
    longform.save_edit(longform_plan_file(sid), longform.editable(made, 300, "souls"))
    window.long_page.open(sid)                      # an old plan: converted to decisions on open
    page = window.long_page
    texts = [page.items.item(i).text() for i in range(page.items.count())]
    assert any(t.startswith("CUT") and "Dead air" in t and t.rstrip().endswith("%") for t in texts)
    assert any(t.startswith("KEEP") and "Death" in t for t in texts)
    assert any(t.startswith("ZOOM") for t in texts) and any(t.startswith("STATIC") for t in texts)
    assert "Stream 5:00" in page.summary.text()
    first_cut = next(i for i in range(page.items.count()) if page.items.item(i).text().startswith("CUT"))
    page.items.item(first_cut).setCheckState(Qt.CheckState.Checked)           # keep it after all
    saved = model.load(sid)
    assert model.in_video(saved.timeline()[0]) and "1 changed by you" in page.summary.text()
    page.show_box.set("zoom")
    page.show_box.changed.emit("zoom")
    assert all(page.items.item(i).text().startswith("ZOOM") for i in range(page.items.count()))
    page.reset()
    assert not model.in_video(model.load(sid).timeline()[0])
    page.leave()


def test_the_inspector_explains_a_decision_and_undo_survives_reopening(window):
    from clipstudio import longform
    from clipstudio.editor import model
    from clipstudio.worker import longform_plan_file
    sid = window.library.add_session("Phantom Blade", "")
    made = longform.plan(300, "souls", [(10, 40), (200, 230)], events=[{"t": 215.0, "kind": "death"}])
    longform.save_edit(longform_plan_file(sid), longform.editable(made, 300, "souls"))
    window.open_long(sid)
    page = window.long_page
    page.seek(100.0)                                # in the dead air between the talking
    text = page.inspector.text()
    assert "CUT" in text and "Dead air" in text and "not measured" in text
    assert "has not been read yet" in text          # no event track yet, and it says so
    page.decide("reject")                           # no to that cut: the stretch stays in
    assert page.decisions.at(100.0)["state"] == "rejected" and page.made["parts"][0][1] > 100
    page.open(sid)                                  # closed and opened again
    assert page.undo_button.isEnabled()
    page.undo()
    assert model.load(sid).at(100.0)["state"] == "proposed"
    page.redo()
    assert model.load(sid).at(100.0)["state"] == "rejected"
    page.zoom_here()                                # a zoom of your own: no confidence, shown as yours
    assert "you made this decision" in page.inspector.text()
    page.leave()


def test_the_inspector_names_the_events_under_a_decision(window):
    from clipstudio import longform
    from clipstudio.editor import signals
    from clipstudio.worker import link_signals, longform_plan_file
    sid = window.library.add_session("Phantom Blade", "")
    made = longform.plan(300, "souls", [(10, 40), (200, 230)], events=[{"t": 215.0, "kind": "death"}])
    longform.save_edit(longform_plan_file(sid), longform.editable(made, 300, "souls"))
    window.open_long(sid)
    track = [dict(signals.event("speech", 200, 230, .9, "speech"), id="e1"),
             dict(signals.event("laugh", 212, 214, .72, "sound", peak=.72), id="e2"),
             dict(signals.event("death screen", 215, 217, .9, "screen"), id="e3")]
    import os
    os.makedirs(os.path.dirname(signals.track_path(sid)), exist_ok=True)
    signals.save_json(signals.track_path(sid), {"key": "", "duration": 300, "events": track})
    link_signals(sid, track)
    page = window.long_page
    page.events_done(sid, {"events": 3})
    page.seek(214.0)
    text = page.inspector.text()
    assert "talk" in text and "laugh 0.72" in text and "death screen" in text
    assert page.timeline.events == track
    page.leave()


def test_the_preview_plays_sped_up_stretches_faster_and_shows_montages(window):
    from clipstudio.editor import decide, model, profiles, signals
    sid = window.library.add_session("BGMI rush", "")
    events = [dict(signals.event("speech", 0, 30, .9, "t"), id="e1"),
              dict(signals.event("speech", 200, 230, .9, "t"), id="e2")]
    found = profiles.load_all([profiles.BUILT_IN])[0]
    calm = lambda n: {"motion": [12.0] * n, "newness": [10.0] * n}     # noqa: E731  calm, repetitive play
    model.create(sid, decide.plan(events, 240, found["battle-royale"], "bgmi", lanes=calm(240)))
    window.open_long(sid)
    page = window.long_page
    assert page.speed_at(100) == 4.0 and page.speed_at(10) == 1.0
    page.seek(100.0)
    page.on_position(100000)
    assert abs(page.player.playbackRate() - 4.0) < 1e-6
    page.play_edit.setChecked(False)
    assert abs(page.player.playbackRate() - 1.0) < 1e-6
    texts = [page.items.item(i).text() for i in range(page.items.count())]
    assert any("sped up 4x" in t for t in texts)
    model.create(sid, decide.plan(events, 480, found["survival-crafting"], "minecraft", lanes=calm(480)))
    page.open(sid)
    pieces = [s for s in page.edit["segments"] if s.get("piece")]
    assert pieces and all(not s["keep"] for s in pieces)          # the gaps between montage moments are skipped
    page.leave()


def test_marking_a_golden_excerpt_blind_and_scoring_the_planners(window, monkeypatch):
    import json
    from clipstudio import longform, worker
    from clipstudio.editor import golden, model
    sid = window.library.add_session("Phantom Blade", "")
    made = longform.plan(900, "souls", [(10, 40), (200, 230), (600, 650)])
    longform.save_edit(worker.longform_plan_file(sid), longform.editable(made, 900, "souls"))
    window.open_long(sid)
    page = window.long_page
    page.seek(180.0)
    page.golden_mode(True)
    assert page.preview.blind and page.timeline.blind and not page.split.widget(1).isVisibleTo(page)
    assert not page.play_edit.isChecked()                       # the raw stream plays while marking
    g = page.timeline.golden
    assert g["start"] == 180.0 and g["end"] == 480.0             # five minutes by default
    page.seek(200.0)
    page.golden_keep()
    page.seek(231.0)
    page.golden_keep()                                          # kept 200 to 231
    before = model.load(sid).timeline()[0]["state"]
    page.flip(0)                                                # no plan edits while marking
    assert model.load(sid).timeline()[0]["state"] == before
    page.golden_name.setText("boss fight")
    page.golden_save()
    saved = json.load(open(golden.user_folder() + "/boss-fight.json"))
    assert saved == {"sid": sid, "start": 180.0, "end": 480.0, "keep": [[200.0, 231.0]], "note": ""}
    monkeypatch.setattr(worker, "classic_parts", lambda lib, s: [(190, 240)])
    monkeypatch.setattr(worker, "context_parts", lambda lib, s: [(199, 232)])
    result = worker.golden_scores(window.library)
    assert result["scores"]["boss-fight"]["context"]["f1"] > result["scores"]["boss-fight"]["classic"]["f1"]
    assert result["context_may_be_default"]
    page.golden_done(result)
    assert "boss-fight: classic" in page.golden_note.text()
    page.golden_mode(False)
    assert not page.preview.blind and page.split.widget(1).isVisibleTo(page)
    page.leave()


def test_marking_outside_the_excerpt_asks_to_move_it(window):
    from clipstudio import longform, worker
    sid = window.library.add_session("Phantom Blade", "")
    made = longform.plan(900, "souls", [(10, 40), (200, 230)])
    longform.save_edit(worker.longform_plan_file(sid), longform.editable(made, 900, "souls"))
    window.open_long(sid)
    page = window.long_page
    said = []
    page.say.connect(lambda text, kind: said.append(text))
    page.seek(100.0)
    page.golden_mode(True)
    assert not page.split_button.isVisibleTo(page)              # plan editing is out of the way while marking
    page.seek(700.0)
    page.golden_keep()                                          # outside 100..400: nothing marked, and it says why
    assert page.timeline.golden["open"] is None and "outside the excerpt" in said[-1]
    page.golden_start()
    page.golden_keep()
    assert page.timeline.golden["open"] == 700.0 and page.timeline.golden["start"] == 700.0
    page.golden_mode(False)
    assert page.split_button.isVisibleTo(page)
    page.leave()


def test_marking_works_with_real_clicks_and_keys(window):
    import json
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication
    from clipstudio import longform, worker
    from clipstudio.editor import golden
    sid = window.library.add_session("Phantom Blade", "")
    made = longform.plan(900, "souls", [(10, 40), (200, 230)])
    longform.save_edit(worker.longform_plan_file(sid), longform.editable(made, 900, "souls"))
    window.show()
    window.activateWindow()
    QTest.qWaitForWindowActive(window, 2000)
    window.open_long(sid)
    page = window.long_page
    said = []
    page.say.connect(lambda text, kind: said.append(text))
    page.seek(300.0)
    QTest.mouseClick(page.golden_button, Qt.MouseButton.LeftButton)        # the button, not the function
    QApplication.processEvents()
    assert page.golden_panel.isVisible() and page.preview.blind
    start = next(b for b in page.golden_panel.findChildren(type(page.golden_button)) if b.text() == "Start here")
    QTest.mouseClick(start, Qt.MouseButton.LeftButton)
    page.seek(310.0)
    QTest.keyClick(page, Qt.Key.Key_G)                                      # the key, as you would press it
    page.seek(340.0)
    QTest.keyClick(page, Qt.Key.Key_G)
    assert page.timeline.golden["keep"] == [[310.0, 340.0]]
    QTest.mouseClick(page.golden_name, Qt.MouseButton.LeftButton)
    QTest.keyClicks(page.golden_name, "boss fight")
    QTest.keyClick(page.golden_name, Qt.Key.Key_Return)                    # back to marking keys
    assert page.golden_name.text() == "boss fight"
    save = next(b for b in page.golden_panel.findChildren(type(page.golden_button)) if b.text() == "Save excerpt")
    QTest.mouseClick(save, Qt.MouseButton.LeftButton)
    assert said and said[-1].startswith("Saved the golden excerpt")
    saved = json.load(open(golden.user_folder() + "/boss-fight.json"))
    assert saved["start"] == 300.0 and saved["keep"] == [[310.0, 340.0]]
    page.leave()


def test_appearance_falls_back_on_anything_unknown():
    from clipstudio.ui import theme as T
    got = T.set_appearance({"accent": "not a colour", "tone": "neon", "text": "huge", "corners": 3, "glow": "yes"})
    assert got == T.APPEARANCE_DEFAULT
    T.set_appearance({"accent": "#4c8dff"})
    T.use("studio")
    assert T.ON.name() == "#ffffff"         # white on blue; dark on orange
    T.set_appearance({})
    T.use("studio")
    assert T.ON.name() != "#ffffff"


def test_picking_an_accent_saves_it_and_switches_to_studio(window):
    from clipstudio.ui import theme as T
    page = window.settings_page
    window.settings.set("look", "midnight")
    page.appearance_changed(accent="#3fbf6f", text="large")
    assert window.settings.get("look") == "studio"
    assert window.settings.get("appearance")["accent"] == "#3fbf6f" and T.A1.name() == "#3fbf6f"
    from PySide6.QtWidgets import QApplication
    assert T.text_size() == 14 and "font-size: 14px" in QApplication.instance().styleSheet()
    page.reset_appearance()
    assert window.settings.get("appearance") == T.APPEARANCE_DEFAULT
