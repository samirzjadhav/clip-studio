"""A live phone: the real video in the real 9:16 layout with the real captions, before anything is exported."""
import time

from PySide6.QtCore import QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QImage, QImageReader, QPainter, QPainterPath, QPen
from PySide6.QtMultimedia import QVideoSink
from PySide6.QtWidgets import QSizePolicy, QWidget

from ..captions import (HOLD, HOOK, TALLY, cam_band, caption_y, float_rect, font_for, game_scaled, group_words, shown,
                        style_of, tally_y, zoom_box)
from .. import popups as popup_fx
from ..effects import tally_at, zoom_at
from . import theme as T
from .cards import cover, rounded
from .fx import alpha, draw_icon, font, glow, tween

CAM_SHARE = 680 / 1920
FPS = 30                # the preview's own frame rate: smooth to the eye, half the work of a 60 fps stream
SMOOTH = Qt.TransformationMode.SmoothTransformation


class Phone(QWidget):
    tapped = Signal()
    cam_dragged = Signal(float, float)      # a floating webcam dropped with its middle here, as shares of the screen
    cam_panned = Signal(float, float)       # the webcam's picture dragged: what shows across and down, -1 to 1
    game_panned = Signal(float, float)      # the game dragged: what shows across and up or down, -1 to 1
    caption_moved = Signal(int, int)        # the caption dropped: its middle across (percent), its height from bottom

    def __init__(self):
        super().__init__()
        self.sink = QVideoSink(self)
        self.sink.videoFrameChanged.connect(self.on_frame)
        self.frame = QImage()           # the latest frame at full size
        self.incoming = None            # a decoded frame not converted yet: only the newest is ever converted
        self.serial = 0
        self.shown_at = 0.0
        self.cache_key = None
        self.small = self.tiny = self.cam_image = QImage()
        self.later = QTimer(self, singleShot=True, timeout=self.update)
        self.layout_name = "auto"
        self.facecam = None
        self.source_size = None
        self.lines = []
        self.time = 0.0
        self.paused = True
        self.pause_mark = 1.0
        self.note = ""
        self.pan = 0.0
        self.cam_size, self.cam_zoom, self.game_zoom = 0.0, 1.0, 0.0
        self.cam_place, self.cam_shape, self.float_size, self.cam_x, self.cam_y = "top", "box", .45, .27, .16
        self.cam_px = self.cam_py = self.game_py = 0.0
        self.press = None           # (what was pressed, where, its values then) until the button is let go
        self.caption_box = None     # where the caption was last drawn, so it can be taken hold of
        self.dragging = False
        self.setMouseTracking(True)
        self.style = style_of({})
        self.words = []
        self.zooms = {}             # stream-time punch-in windows, from effects.zoom_windows
        self.hook = []              # hook lines, shown while the finished clip is under hook_end seconds in
        self.hook_end = 0.0
        self.tally = []             # [(finished-clip seconds, label)] from effects.tally
        self.stickers = []          # [(start, end, kind)] in finished-clip seconds, from popups.stickers
        self.sticker_images = {}
        self.out_time = None        # where the playhead is in the finished clip, None inside a cut
        self.setMinimumSize(200, 340)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Expanding)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def sizeHint(self):
        from PySide6.QtCore import QSize
        return QSize(300, 520)

    def on_frame(self, frame):
        """Only notes the frame. Converting every decoded frame of a 1080p60 stream on the UI thread was the lag:
        now frames that arrive faster than the preview draws are skipped, and only the newest one is converted."""
        self.incoming = frame
        wait = self.shown_at + 1 / FPS - time.monotonic()
        if wait <= 0:
            self.update()
        elif not self.later.isActive():
            self.later.start(int(wait * 1000) + 1)

    def clear(self):
        self.incoming = None
        self.frame = QImage()
        self.cache_key = None
        self.update()

    def take_frame(self):
        if self.incoming is None:
            return
        image = self.incoming.toImage()
        self.incoming = None
        self.shown_at = time.monotonic()
        if not image.isNull():
            self.frame = image
            self.serial += 1

    def prepare(self, s):
        """The frame at the size it is drawn, built once per frame instead of being scaled down on every repaint."""
        dpr = self.devicePixelRatioF()
        key = (self.serial, int(s.width() * dpr), int(s.height() * dpr), self.facecam, self.source_size,
               self.cam_size, self.cam_zoom, self.cam_px, self.cam_py)
        if key == self.cache_key:
            return
        self.cache_key = key
        image = self.frame
        self.small = image          # drawn straight from the frame: a smooth pre-scale costs more than it saves
        quarter = image.scaled(max(image.width() // 8, 48), max(image.height() // 8, 27))
        self.tiny = quarter.scaled(48, 27, Qt.AspectRatioMode.IgnoreAspectRatio, SMOOTH)
        self.cam_image = QImage()
        cam = self.scaled_cam(image)
        if cam:
            crop = image.copy(*cam)
            if not crop.isNull():
                k = max(s.width() * dpr / crop.width(), s.height() * self.cam_share() * dpr / crop.height())
                self.cam_image = crop.scaled(int(crop.width() * k) + 1, int(crop.height() * k) + 1,
                                             Qt.AspectRatioMode.IgnoreAspectRatio, SMOOTH) if k < .9 else crop

    def showEvent(self, event):
        self.cache_key = None
        super().showEvent(event)

    def set_clip(self, words, layout, facecam):
        self.words = words
        self.lines = group_words(words, self.style["words"], max_span=self.style["span"])
        self.layout_name = layout
        self.facecam = facecam
        self.update()

    LOOK = ("cam_size", "cam_zoom", "game_zoom", "cam_place", "cam_shape", "float_size", "cam_x", "cam_y", "cam_px",
            "cam_py", "game_py", "pan")

    def set_look(self, look):
        """The streamer's webcam and game settings (edit.DEFAULTS names), drawn the way the export makes them."""
        changed = False
        for key in self.LOOK:
            if key in look and getattr(self, key) != look[key]:
                setattr(self, key, look[key])
                changed = True
        if changed:
            self.update()

    def parts(self, s=None):
        """{"cam": rect, "game": rect} on the drawn phone screen for the webcam layouts, so a drag knows what it holds."""
        s = s or self.screen_rect()
        has_cam = not self.cam_image.isNull()
        layout = "float" if self.layout_name == "auto" and has_cam else self.layout_name
        if layout == "stack" and has_cam:
            band = s.height() * self.cam_share()
            if self.cam_place == "bottom":
                return {"game": QRectF(s.x(), s.y(), s.width(), s.height() - band),
                        "cam": QRectF(s.x(), s.bottom() - band, s.width(), band)}
            return {"cam": QRectF(s.x(), s.y(), s.width(), band),
                    "game": QRectF(s.x(), s.y() + band, s.width(), s.height() - band)}
        if layout == "float" and has_cam:
            return {"float": self.float_on_screen(s), "game": s}
        if layout == "crop":
            return {"game": s}
        return {}

    def float_on_screen(self, s=None):
        """The floating webcam's rectangle on the drawn phone screen, or None when it is not floating."""
        if self.layout_name not in ("auto", "float") or self.cam_image.isNull() or not self.facecam:
            return None
        s = s or self.screen_rect()
        left, top, w, h = float_rect(self.facecam, (1080, 1920), self.float_size, self.cam_x, self.cam_y,
                                     self.cam_shape == "circle", self.cam_zoom, self.source_size)
        k = s.width() / 1080
        return QRectF(s.x() + left * k, s.y() + top * k, w * k, h * k)

    def held(self, pos):
        if self.caption_box is not None and self.caption_box.adjusted(-8, -8, 8, 8).contains(pos):
            return "caption", self.caption_box
        for name in ("float", "cam", "game"):
            rect = self.parts().get(name)
            if rect is not None and rect.contains(pos):
                return name, rect
        return None, None

    def set_style(self, pan, style):
        """Everything the export will do to the picture, so the preview never lies."""
        if pan is not None:
            self.pan = pan
        if (style["words"], style["span"]) != (self.style["words"], self.style["span"]):
            self.lines = group_words(self.words, style["words"], max_span=style["span"])
        self.style = style
        self.update()

    def set_layout(self, layout):
        self.layout_name = layout
        self.update()

    def set_effects(self, zooms, hook, hook_end, tally=None, stickers=None):
        self.zooms, self.hook, self.hook_end = zooms, hook, hook_end
        if tally is not None:
            self.tally = tally
        if stickers is not None:
            self.stickers = stickers
        self.update()

    def set_time(self, t, out=None):
        self.time = t
        self.out_time = out
        if self.paused or self.incoming is None:
            self.update()           # while playing, the next frame repaints anyway

    def set_paused(self, paused):
        self.paused = paused
        tween(self, "pause_mark", 1 if paused else 0, 180)

    DRAG = 6        # pixels the pointer must move before a press is a drag rather than a click (play/pause)

    def mousePressEvent(self, event):
        name, rect = self.held(event.position())
        self.press = (name, rect, event.position(), (self.cam_x, self.cam_y, self.cam_px, self.cam_py, self.pan,
                                                     self.game_py, float(self.style.get("x", 50)),
                                                     caption_y(self.style, self.stacked())))
        self.dragging = False

    def mouseMoveEvent(self, event):
        if self.press is None or self.press[0] is None:
            name, _ = self.held(event.position())
            self.setCursor(Qt.CursorShape.OpenHandCursor if name else Qt.CursorShape.PointingHandCursor)
            return
        name, rect, start, (x, y, px, py, pan, game_py, cap_x, cap_y) = self.press
        d = event.position() - start
        if not self.dragging and abs(d.x()) + abs(d.y()) < self.DRAG:
            return
        self.dragging = True
        self.setCursor(Qt.CursorShape.ClosedHandCursor)
        s = self.screen_rect()

        def held_in(value, delta, span):
            return min(max(value - delta / max(span / 2, 1), -1.0), 1.0)
        if name == "caption":                   # the caption goes where it is dragged
            self.style = dict(self.style, place="custom",
                              x=min(max(cap_x + d.x() / s.width() * 100, 5), 95),
                              y=min(max(cap_y - d.y() / s.height() * 1920, 120), 1800))
        elif name == "float":                   # the webcam box goes where it is dragged
            self.cam_x = min(max(x + d.x() / s.width(), 0.0), 1.0)
            self.cam_y = min(max(y + d.y() / s.height(), 0.0), 1.0)
        elif name == "cam":                     # the picture inside the strip follows the pointer
            self.cam_px, self.cam_py = held_in(px, d.x(), rect.width()), held_in(py, d.y(), rect.height())
        else:
            self.pan, self.game_py = held_in(pan, d.x(), rect.width()), held_in(game_py, d.y(), rect.height())
        self.update()

    def mouseReleaseEvent(self, event):
        press, self.press = self.press, None
        if not self.dragging:
            self.tapped.emit()                  # a click, not a drag: play or pause as before
            return
        self.dragging = False
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        name = press[0]
        if name == "caption":
            self.caption_moved.emit(int(round(self.style["x"])), int(round(self.style["y"])))
        elif name == "float":
            left, top, w, h = float_rect(self.facecam, (1080, 1920), self.float_size, self.cam_x, self.cam_y,
                                         self.cam_shape == "circle", self.cam_zoom, self.source_size)
            self.cam_x, self.cam_y = (left + w / 2) / 1080, (top + h / 2) / 1920     # where it really stays
            self.cam_dragged.emit(round(self.cam_x, 3), round(self.cam_y, 3))
        elif name == "cam":
            self.cam_panned.emit(round(self.cam_px, 3), round(self.cam_py, 3))
        else:
            self.game_panned.emit(round(self.pan, 3), round(self.game_py, 3))

    def screen_rect(self):
        h = self.height() - 10
        w = h * 9 / 16
        if w > self.width() - 16:
            w = self.width() - 16
            h = w * 16 / 9
        return QRectF((self.width() - w) / 2, (self.height() - h) / 2, w, h)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        s = self.screen_rect()
        body = s.adjusted(-5, -5, 5, 5)
        glow(p, body, 22, T.A1, 1.1, 8)
        p.setBrush(T.DEEP)
        p.setPen(QPen(alpha(T.TEXT, 50), 1.2))
        p.drawRoundedRect(body, 22, 22)
        p.save()
        p.setClipPath(rounded(s, 18))
        p.fillRect(s, T.deep())
        self.take_frame()
        if not self.frame.isNull():
            self.draw_video(p, s)
        elif self.note:
            p.setPen(T.MUTE)
            p.setFont(font(12))
            p.drawText(s.adjusted(16, 0, -16, 0), Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, self.note)
        self.draw_stickers(p, s)
        self.draw_caption(p, s)
        self.draw_hook(p, s)
        self.draw_tally(p, s)
        p.restore()
        p.setBrush(T.DEEP)
        p.setPen(Qt.PenStyle.NoPen)
        p.drawRoundedRect(QRectF(s.center().x() - 26, s.y() + 7, 52, 10), 5, 5)
        if self.pause_mark > .01:
            c = s.center()
            p.setOpacity(self.pause_mark)
            p.setBrush(T.deep(170))
            p.drawEllipse(c, 28, 28)
            draw_icon(p, "play", QRectF(c.x() - 14, c.y() - 14, 28, 28), T.TEXT, 1.5, fill=True)
            p.setOpacity(1)

    def stacked(self):
        """Where the webcam ends on a 1920-high frame when the preview shows it over the game, as
        render.seam decides for the export; False when it does not."""
        if self.cam_image.isNull():
            return False
        if self.layout_name == "stack":
            band = cam_band(self.facecam, size=self.cam_size)
            return -(1920 - band) if self.cam_place == "bottom" else band
        if self.layout_name in ("auto", "float"):
            _, top, _, height = float_rect(self.facecam, (1080, 1920), self.float_size, self.cam_x, self.cam_y,
                                           self.cam_shape == "circle", self.cam_zoom, self.source_size)
            return top + height + 50                    # render.UNDER_FRAME
        return False

    def cam_share(self):
        """The webcam's share of the phone's height in the stacked layout."""
        return cam_band(self.facecam, size=self.cam_size) / 1920 if self.facecam else CAM_SHARE

    def draw_video(self, p, s):
        self.prepare(s)
        image = self.small
        layout = self.layout_name
        has_cam = not self.cam_image.isNull()
        if layout == "auto":
            layout = "float" if has_cam else "blur"     # Auto with a webcam is the Framed look
        zoom = zoom_at(self.zooms, self.time)
        game, cam = zoom.get("game", 1.0), zoom.get("cam", 1.0)
        if layout == "stack" and has_cam:
            band = s.height() * self.cam_share()
            if self.cam_place == "bottom":
                game_part = QRectF(s.x(), s.y(), s.width(), s.height() - band)
                cam_part = QRectF(s.x(), game_part.bottom(), s.width(), band)
            else:
                cam_part = QRectF(s.x(), s.y(), s.width(), band)
                game_part = QRectF(s.x(), cam_part.bottom(), s.width(), s.height() - band)
            self.fill(p, self.cam_image, cam_part, self.cam_px, cam, self.cam_py)
            self.fill_game(p, image, game_part, s.height(), game)
        elif layout == "float" and has_cam:
            self.fill_game(p, image, s, s.height(), game)
            self.draw_float(p, s, cam)
        elif layout == "crop":
            self.fill(p, image, s, self.pan, game)
        else:
            self.fill(p, self.tiny, s, zoom=game)
            p.fillRect(s, QColor(0, 0, 0, 60))
            height = s.width() * image.height() / max(image.width(), 1)
            p.drawImage(QRectF(s.x(), s.center().y() - height / 2, s.width(), height), image,
                        self.unzoom(QRectF(0, 0, image.width(), image.height()), image, game))

    def draw_float(self, p, s, zoom=1.0):
        """The floating webcam over the game: a white-bordered box or a round bubble with a white ring."""
        r = self.float_on_screen(s)
        k = s.width() / 1080
        p.save()
        if self.cam_shape == "circle":
            path = QPainterPath()
            path.addEllipse(r)
            p.setClipPath(path)
            self.fill(p, self.cam_image, r, self.cam_px, zoom, self.cam_py)
            p.setClipping(False)
            p.setPen(QPen(QColor(235, 235, 235), max(6 * k * 2, 1.0)))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(r.adjusted(3 * k, 3 * k, -3 * k, -3 * k))
        else:
            p.fillRect(r, QColor(255, 255, 255))
            border = max(5 * k, 1.0)
            self.fill(p, self.cam_image, r.adjusted(border, border, -border, -border), self.cam_px, zoom, self.cam_py)
        p.restore()

    def fill_game(self, p, image, rect, screen_height, zoom=1.0):
        """The game under the webcam at the streamer's Game zoom, as render.layout_filter makes it."""
        area = (1080, max(int(round(1920 * rect.height() / max(screen_height, 1))), 2))
        gw, gh = game_scaled((image.width(), image.height()), area, self.game_zoom)
        k = rect.width() / 1080                 # export pixels to preview pixels
        if gh >= area[1]:
            scale = gw * k / image.width()
            w, h = rect.width() / scale, rect.height() / scale
            source = QRectF((image.width() - w) * (self.pan + 1) / 2, (image.height() - h) * (self.game_py + 1) / 2, w, h)
            p.drawImage(rect, image, self.unzoom(source, image, zoom))
            return
        self.fill(p, self.tiny, rect, zoom=zoom)
        p.fillRect(rect, QColor(0, 0, 0, 60))
        height = gh * k
        scale = gw * k / image.width()
        w = rect.width() / scale
        source = QRectF((image.width() - w) * (self.pan + 1) / 2, 0, w, image.height())
        p.drawImage(QRectF(rect.x(), rect.y() + (rect.height() - height) * (self.game_py + 1) / 2, rect.width(), height),
                    image, self.unzoom(source, image, zoom))

    @staticmethod
    def unzoom(r, image, zoom):
        """The part of the picture that shows when it is zoomed around its centre, as the export does."""
        if zoom == 1.0:
            return r
        cx, cy = image.width() / 2, image.height() / 2
        return QRectF(cx + (r.x() - cx) / zoom, cy + (r.y() - cy) / zoom, r.width() / zoom, r.height() / zoom)

    @classmethod
    def fill(cls, p, image, rect, pan=0.0, zoom=1.0, pan_y=0.0):
        scale = max(rect.width() / image.width(), rect.height() / image.height())
        w, h = rect.width() / scale, rect.height() / scale
        source = QRectF((image.width() - w) * (pan + 1) / 2, (image.height() - h) * (pan_y + 1) / 2, w, h)
        p.drawImage(rect, image, cls.unzoom(source, image, zoom))

    def outlined(self, p, path, fill, outline, width):
        p.setPen(QPen(outline, width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(path)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(fill)
        p.drawPath(path)

    def draw_stickers(self, p, s):
        """The kill or death pop-up where render.popup_graph lays it: same place, size, pop and fade."""
        t = self.out_time
        if t is None:
            return
        for at, end, kind, path in self.stickers:
            if not at <= t < end:
                continue
            u = t - at
            image = self.sticker_frame(path, u)
            if image is None or image.isNull():
                return
            k = s.width() / 1080
            cx, cy = popup_fx.position(self.stacked())
            w = popup_fx.SIZE * popup_fx.scale_at(u) * k
            h = w * image.height() / max(image.width(), 1)
            p.save()
            p.setOpacity(popup_fx.opacity_at(u, end - at))
            p.drawImage(QRectF(s.x() + cx * k - w / 2, s.y() + cy * k - h / 2, w, h), image)
            p.restore()

    def sticker_frame(self, path, u):
        """The picture u seconds into the pop-up: a GIF's frame at that time, looping as the export loops it."""
        frames = self.sticker_images.get(path)
        if frames is None:
            frames = []
            reader = QImageReader(path)
            while True:
                image = reader.read()
                if image.isNull():
                    break
                frames.append((image, max(reader.nextImageDelay(), 20) / 1000))
                if not reader.supportsAnimation() or 0 < reader.imageCount() <= len(frames):
                    break
            self.sticker_images[path] = frames
        if not frames:
            return None
        cycle = sum(d for _, d in frames)
        at = u % cycle if cycle else 0
        for image, delay in frames:
            if at < delay:
                return image
            at -= delay
        return frames[-1][0]

    def draw_tally(self, p, s):
        """The kill count where captions.tally_events puts it, popping in at the kill and fading at its end."""
        if self.out_time is None or not self.tally:
            return
        shown_now = tally_at(self.tally, self.out_time)
        if not shown_now:
            return
        label, since = shown_now
        k = s.width() / 1080
        f = QFont()
        f.setFamilies([TALLY["font"], "Segoe UI"])
        f.setBold(True)
        f.setPixelSize(100)
        f.setPixelSize(max(int(TALLY["size"] * k * 100 / QFontMetricsF(f).height()), 6))
        f.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 2 * k)
        metrics = QFontMetricsF(f)
        pop = TALLY["pop"] / 100
        grow = pop + (1 - pop) * min(since / (TALLY["pop_ms"] / 1000), 1)
        cx, top = s.center().x(), s.y() + tally_y(self.style, self.stacked(), bool(self.lines)) * k
        p.save()
        p.translate(cx, top + metrics.height() / 2)
        p.scale(grow, grow)
        p.translate(-cx, -(top + metrics.height() / 2))
        path = QPainterPath()
        path.addText(cx - metrics.horizontalAdvance(label) / 2, top + metrics.ascent(), f, label)
        self.outlined(p, path, QColor("#" + TALLY["color"]), QColor(0, 0, 0), max(TALLY["outline"] * 2 * k, 1.0))
        p.restore()

    def draw_hook(self, p, s):
        """The hook exactly where and how captions.hook_event places it: top centre, popping in, fading out."""
        t = self.out_time
        if not self.hook or t is None or t >= self.hook_end:
            return
        k = s.width() / 1080
        f = QFont()
        f.setFamilies([font_for(" ".join(self.hook), {"font": HOOK["font"]}), "Segoe UI", "Nirmala UI"])
        f.setBold(True)
        # The export's font size is the full line height (ascent plus descent), Qt's is the em, so measure and match.
        want = HOOK["size"] * k
        f.setPixelSize(100)
        f.setPixelSize(max(int(want * 100 / QFontMetricsF(f).height()), 6))
        metrics = QFontMetricsF(f)
        grow = .01 * HOOK["pop"] + (1 - .01 * HOOK["pop"]) * min(t / (HOOK["pop_ms"] / 1000), 1)
        fade = HOOK["fade_ms"] / 1000
        p.save()
        p.setOpacity(min((self.hook_end - t) / fade, 1.0))
        cx, top = s.center().x(), s.y() + HOOK["y"] * k
        block = metrics.height() * len(self.hook)
        p.translate(cx, top + block / 2)
        p.scale(grow, grow)
        p.translate(-cx, -(top + block / 2))
        for i, line in enumerate(self.hook):
            path = QPainterPath()
            path.addText(cx - metrics.horizontalAdvance(line) / 2, top + metrics.ascent() + i * metrics.height(), f, line)
            p.save()
            p.translate(HOOK["shadow"] * k, HOOK["shadow"] * k)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(0, 0, 0, 160))
            p.drawPath(path)
            p.restore()
            p.setPen(QPen(QColor(0, 0, 0), max(HOOK["outline"] * 2 * k, 1.0), Qt.PenStyle.SolidLine,
                          Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPath(path)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(255, 255, 255))
            p.drawPath(path)
        p.restore()

    def scaled_cam(self, image):
        if not self.facecam or not self.source_size:
            return None
        k = image.width() / max(self.source_size[0], 1)
        return tuple(int(v * k) for v in zoom_box(self.facecam, self.cam_zoom, self.source_size, self.cam_px,
                                                  self.cam_py))

    def draw_caption(self, p, s):
        """Draws the caption exactly as captions.build_ass styles it for the export."""
        st = self.style
        line = next((l for l in self.lines if l[0]["s"] <= self.time <= l[-1]["e"] + HOLD), None)
        if not line:
            if self.press is None or self.press[0] != "caption":
                self.caption_box = None
            return
        k = s.width() / 1080                    # export pixels to preview pixels
        texts = [shown(w["w"], st) for w in line]
        f = QFont()
        f.setFamilies([font_for(" ".join(texts), st), "Nirmala UI", "Segoe UI"])
        f.setPixelSize(max(int(st["size"] * k * 0.92), 6))
        f.setBold(bool(st["bold"]))
        f.setItalic(bool(st["italic"]))
        f.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, st["spacing"] * k)
        metrics = QFontMetricsF(f)
        space = metrics.horizontalAdvance(" ")
        widths = [metrics.horizontalAdvance(t) for t in texts]
        total = sum(widths) + space * (len(texts) - 1)
        base_y = s.y() + s.height() * (1920 - caption_y(st, self.stacked())) / 1920 - metrics.descent()
        current = next((i for i in range(len(line) - 1, -1, -1) if line[i]["s"] <= self.time), 0)
        since_line = self.time - line[0]["s"]
        since_word = self.time - line[current]["s"]

        p.save()
        cx = s.x() + s.width() * min(max(float(st.get("x", 50)), 0), 100) / 100
        cy = base_y - metrics.ascent() / 2
        self.caption_box = QRectF(cx - total / 2, base_y - metrics.ascent(), total, metrics.height())
        p.translate(cx, cy)
        p.rotate(-st["tilt"])                   # ASS turns counter-clockwise for positive angles
        scale, opacity, lift = 1.0, 1.0, 0.0
        if st["animation"] == "bounce":
            scale = 0.7 + 0.38 * min(since_line / .11, 1) if since_line < .11 else                 1.08 - 0.08 * min((since_line - .11) / .08, 1)
        elif st["animation"] == "fade" or (st["animation"] == "slide" and since_line < .16):
            opacity = min(since_line / (0.14 if st["animation"] == "fade" else 0.1), 1)
            lift = 0 if st["animation"] == "fade" else 26 * k * (1 - min(since_line / .16, 1))
        p.scale(scale, scale)
        p.translate(-cx, -cy + lift)
        p.setOpacity(opacity)

        x0 = cx - total / 2
        if st["box"]:
            pad = 14 * k
            box = QRectF(x0 - pad, base_y - metrics.ascent() - pad, total + 2 * pad, metrics.height() + 2 * pad)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(alpha(QColor("#" + st["box_color"]), int(255 * st["box_opacity"] / 100)))
            p.drawRect(box)
        x = x0
        for i, text in enumerate(texts):
            path = QPainterPath()
            path.addText(0, 0, f, text)
            grow = 1.0
            if i == current and st["animation"] == "pop":
                grow = 1 + .24 * min(since_word / .07, 1) if since_word < .07 else 1.24 - .12 * min((since_word - .07) / .08, 1)
            p.save()
            p.translate(x + widths[i] / 2, base_y - metrics.ascent() / 3)
            p.scale(grow, grow)
            p.translate(-widths[i] / 2, metrics.ascent() / 3)
            spoken = i == current and st["highlight_mode"] in ("color", "box")
            if st["shadow"] and not st["box"]:
                p.save()
                p.translate(st["shadow"] * k, st["shadow"] * k)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(alpha(QColor("#" + st["shadow_color"]), 160))
                p.drawPath(path)
                p.restore()
            ring = st["outline_width"] if not st["box"] else 0
            ring_color = QColor("#" + st["outline"])
            if spoken and st["highlight_mode"] == "box":
                ring, ring_color = max(st["outline_width"], 6) + 10, QColor("#" + st["highlight"])
            if ring:
                p.setPen(QPen(ring_color, max(ring * 2 * k, 1.0), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                              Qt.PenJoinStyle.RoundJoin))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawPath(path)
            p.setPen(Qt.PenStyle.NoPen)
            fill = QColor("#" + (st["highlight"] if spoken and st["highlight_mode"] == "color" else st["text"]))
            p.setBrush(fill)
            p.drawPath(path)
            if st["highlight_mode"] == "fill":      # karaoke: the colour sweeps across each word as it is said
                w = line[i]
                end = line[i + 1]["s"] if i + 1 < len(line) else line[-1]["e"]
                done = 1.0 if self.time >= end else max(0.0, (self.time - w["s"]) / max(end - w["s"], .01))
                if done > 0:
                    p.save()
                    p.setClipRect(QRectF(-4, -metrics.ascent() - 4, widths[i] * done + 4, metrics.height() + 8))
                    p.setBrush(QColor("#" + st["highlight"]))
                    p.drawPath(path)
                    p.restore()
            p.restore()
            x += widths[i] + space
        p.restore()