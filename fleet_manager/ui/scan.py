"""Scan a document on the PC: from a file or the webcam, straightened and cleaned, with OCR suggestions."""
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QHBoxLayout, QLabel,
                               QMessageBox, QPlainTextEdit, QVBoxLayout, QWidget)

from .. import scanner
from .common import button, label
from .responsive import FlowLayout, fit_to_screen


class CameraDialog(QDialog):
    """Live webcam view; Capture takes the picture."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Webcam")
        fit_to_screen(self, 900, 700)
        self.image: QImage | None = None
        from PySide6.QtMultimedia import QCamera, QImageCapture, QMediaCaptureSession, QMediaDevices
        from PySide6.QtMultimediaWidgets import QVideoWidget
        cams = QMediaDevices.videoInputs()
        lay = QVBoxLayout(self)
        if not cams:
            lay.addWidget(label("No camera found on this computer. Use 'From file' with a photo or scan instead.",
                                "muted"))
            close = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
            close.rejected.connect(self.reject)
            lay.addWidget(close)
            return
        self.pick = QComboBox()
        for c in cams:
            self.pick.addItem(c.description(), c)
        self.session = QMediaCaptureSession(self)
        self.camera = QCamera(cams[0])
        self.capture = QImageCapture(self)
        self.view = QVideoWidget()
        self.session.setCamera(self.camera)
        self.session.setImageCapture(self.capture)
        self.session.setVideoOutput(self.view)
        self.capture.imageCaptured.connect(self._taken)
        self.capture.errorOccurred.connect(lambda _i, _e, msg: QMessageBox.warning(self, "Webcam", msg))
        self.pick.currentIndexChanged.connect(self._switch)
        bar = FlowLayout()
        bar.addWidget(label("Hold the whole document flat in view, in good light.", "muted"), 1)
        bar.addWidget(self.pick)
        bar.addWidget(button("Capture", self.capture.capture, "primary"))
        lay.addWidget(self.view, 1)
        lay.addLayout(bar)
        self.camera.start()

    def _switch(self, *_: Any) -> None:
        from PySide6.QtMultimedia import QCamera
        self.camera.stop()
        self.camera = QCamera(self.pick.currentData())
        self.session.setCamera(self.camera)
        self.camera.start()

    def _taken(self, _id: int, image: QImage) -> None:
        self.image = image
        self.camera.stop()
        self.accept()

    def reject(self) -> None:  # noqa: D102
        if hasattr(self, "camera"):
            self.camera.stop()
        super().reject()


class ScanDialog(QDialog):
    """Pick the source, clean the image up, read the text. Afterwards: image (cleaned), text and suggestions."""

    def __init__(self, parent: QWidget | None = None, title: str = "Scan a document",
                 expected: list[str] | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        fit_to_screen(self, 1100, 820)
        self.expected = expected or []
        self.original: QImage | None = None
        self.image: QImage | None = None
        self.text = ""
        self.found: dict[str, Any] = {"numbers": [], "expiry": None, "issue": None, "dates": []}
        self.turns = 0
        self.before, self.after = QLabel(), QLabel()
        for w in (self.before, self.after):
            w.setAlignment(Qt.AlignmentFlag.AlignCenter)
            w.setMinimumSize(420, 380)
            w.setStyleSheet("background: #0b1220; border: 1px solid #223047; border-radius: 8px;")
        self.before.setText("No image yet")
        self.crop, self.clean = QCheckBox("Find and straighten the page"), QCheckBox("Clean up (shadows, contrast)")
        for w in (self.crop, self.clean):
            w.setChecked(True)
            w.toggled.connect(self._redo)
        self.ocr_text = QPlainTextEdit()
        self.ocr_text.setReadOnly(True)
        self.ocr_text.setFixedHeight(110)
        self.ocr_text.setPlaceholderText("Text read from the document appears here (Read text).")
        self.status = label("", "muted")
        self.status.setWordWrap(True)
        src = FlowLayout()
        src.addWidget(button("From file...", self._from_file))
        src.addWidget(button("Webcam...", self._from_camera))
        src.addWidget(button("⟲", lambda: self._rotate(-1), "ghost", "Rotate left"))
        src.addWidget(button("⟳", lambda: self._rotate(1), "ghost", "Rotate right"))
        src.addWidget(self.crop)
        src.addWidget(self.clean)
        src.addWidget(button("Read text (OCR)", self._read, "primary"))
        pics = QHBoxLayout()
        for title_text, w in (("Original", self.before), ("Cleaned", self.after)):
            col = QVBoxLayout()
            col.addWidget(label(title_text, "factLabel"))
            col.addWidget(w, 1)
            pics.addLayout(col, 1)
        box = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.ok = box.button(QDialogButtonBox.StandardButton.Ok)
        self.ok.setText("Use this scan")
        self.ok.setProperty("variant", "primary")
        self.ok.setVisible(False)
        box.accepted.connect(self.accept)
        box.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 14, 18, 12)
        lay.addLayout(src)
        lay.addLayout(pics, 1)
        lay.addWidget(self.ocr_text)
        lay.addWidget(self.status)
        lay.addWidget(box)
        if not scanner.ocr_available():
            self.status.setText("Text reading is not available on this computer; the scan is still cleaned and saved.")

    def _set_source(self, img: QImage) -> None:
        self.original, self.turns, self.text = img, 0, ""
        self.ocr_text.clear()
        self.before.setPixmap(QPixmap.fromImage(img).scaled(self.before.size(), Qt.AspectRatioMode.KeepAspectRatio,
                                                            Qt.TransformationMode.SmoothTransformation))
        self._redo()

    def _from_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Choose the photo or scan", "",
                                              "Documents (*.jpg *.jpeg *.png *.pdf)")
        if path:
            try:
                self._set_source(scanner.load(path))
            except ValueError as exc:
                QMessageBox.warning(self, "Scan", str(exc))

    def _from_camera(self) -> None:
        dlg = CameraDialog(self)
        if dlg.exec() == QDialog.DialogCode.Accepted and dlg.image is not None:
            self._set_source(dlg.image)

    def _rotate(self, step: int) -> None:
        self.turns += step
        self._redo()

    def _redo(self, *_: Any) -> None:
        if self.original is None:
            return
        self.image, cropped = scanner.process(self.original, self.crop.isChecked(), self.clean.isChecked(), self.turns)
        self.after.setPixmap(QPixmap.fromImage(self.image).scaled(self.after.size(), Qt.AspectRatioMode.KeepAspectRatio,
                                                                  Qt.TransformationMode.SmoothTransformation))
        self.status.setText(("Page found and straightened. " if cropped else
                             "Using the whole picture (no page edges found). " if self.crop.isChecked() else "")
                            + "Read the text to get suggestions, or use the scan as it is.")
        self.ok.setVisible(True)

    def _read(self) -> None:
        if self.image is None:
            QMessageBox.information(self, "Scan", "Choose a file or take a picture first.")
            return
        if not scanner.ocr_available():
            QMessageBox.information(self, "Scan", "Text reading needs Windows 10 or later with the OCR feature.")
            return
        try:
            self.text = scanner.read_text(self.image)
        except Exception as exc:  # noqa: BLE001  OCR language missing, engine error
            QMessageBox.warning(self, "Scan", f"The text could not be read: {exc}")
            return
        self.ocr_text.setPlainText(self.text or "(no text found: try better light, or rotate the image)")
        self.found = scanner.suggest(self.text, self.expected)
        parts = []
        if self.found["numbers"]:
            parts.append("number " + str(self.found["numbers"][0]))
        if self.found["expiry"]:
            parts.append(f"expiry {self.found['expiry']}")
        if self.found["issue"]:
            parts.append(f"issued {self.found['issue']}")
        self.status.setText("Suggested: " + ", ".join(parts) + ". Check them against the document before saving."
                            if parts else "No document number or date recognised; type them in.")

    def jpeg(self) -> bytes:
        """The cleaned scan, compact enough to store (JPEG; grey levels)."""
        return scanner.png_bytes(self.image, "JPG", 85) if self.image is not None else b""
