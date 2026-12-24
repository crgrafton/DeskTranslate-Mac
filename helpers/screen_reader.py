import json
import glob
import os
import time
import urllib.error
import urllib.request

import pytesseract
from PIL import ImageGrab, ImageOps
from PyQt6 import QtWidgets, QtCore, QtGui
from PyQt6.QtTextToSpeech import QTextToSpeech
from deep_translator import (GoogleTranslator,
                             PonsTranslator,
                             MyMemoryTranslator,
                             LingueeTranslator)
import pyautogui

pytesseract.pytesseract.tesseract_cmd = glob.glob(r'/opt/homebrew/Cellar/tesseract/5.*.*/bin/tesseract')[0]
locales = open('languageLists/locales.json', 'r')
locales_json = json.load(locales)
locales.close()

mutex = QtCore.QMutex()


def get_locale(lang):
    output = None
    if 'zh' in lang:
        output = lang.replace('-', '_')
    if lang in locales_json:
        output = lang + '_' + locales_json[lang][0]

    return QtCore.QLocale(output)


class Worker(QtCore.QObject):
    text_translated = QtCore.pyqtSignal(str)

    def __init__(self, snip_window, image_lang_code, trans_lang_code, is_text2speech_enabled, ui, translator_engine,
                 img_lang, trans_lang):
        super().__init__()
        self.engine = None
        self.x1 = min(snip_window.begin.x(), snip_window.end.x())
        self.y1 = min(snip_window.begin.y(), snip_window.end.y())
        self.x2 = max(snip_window.begin.x(), snip_window.end.x())
        self.y2 = max(snip_window.begin.y(), snip_window.end.y())
        self.image_lang_code = image_lang_code
        self.trans_lang_code = trans_lang_code
        self.is_text2speech_enabled = is_text2speech_enabled
        self.ui = ui
        self.running = True
        self.translator_engine = translator_engine
        self.current_extracted_text = None
        self._empty_frames = 0
        self.img_lang = img_lang.lower()
        self.trans_lang = trans_lang.lower()

    def stop_running(self):
        self.running = False

    def start_running(self):
        self.running = True

    def sstop(self):
        try:
            self.engine.stop()
        except AttributeError as e:
            print(f"Unable to stop engine: {e}")

    def _translate_openrouter(self, text):
        api_key = os.environ.get("OPENROUTER_API_KEY")
        if not api_key:
            raise RuntimeError("OPENROUTER_API_KEY environment variable is not set")

        model = os.environ.get("OPENROUTER_MODEL", "openrouter/free")
        payload = json.dumps({
            "model": model,
            "temperature": 0,
            "messages": [
                {
                    "role": "system",
                    "content": (
                        f"Translate the following {self.img_lang} text to {self.trans_lang}. "
                        "Return only the translated text with no extra commentary."
                    ),
                },
                {"role": "user", "content": text},
            ],
        }).encode("utf-8")

        req = urllib.request.Request(
            "https://openrouter.ai/api/v1/chat/completions",
            data=payload,
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        content = (data["choices"][0]["message"].get("content") or "").strip()
        if not content:
            raise ValueError("Empty response from OpenRouter")
        return content

    def _translate_text(self, text):
        engines = {
            "GoogleTranslator": lambda t: GoogleTranslator(source='auto', target=self.trans_lang_code).translate(t),
            "PonsTranslator": lambda t: PonsTranslator(source=self.img_lang, target=self.trans_lang).translate(t),
            "LingueeTranslator": lambda t: LingueeTranslator(source=self.img_lang, target=self.trans_lang).translate(t),
            "MyMemoryTranslator": lambda t: MyMemoryTranslator(source=self.img_lang, target=self.trans_lang).translate(t),
            "OpenRouter": self._translate_openrouter,
        }
        translator_fn = engines.get(self.translator_engine, engines["MyMemoryTranslator"])
        return translator_fn(text)

    def run(self):
        while self.running:
            mutex.lock()
            try:
                print(f'enabled: {self.is_text2speech_enabled}')
                img = ImageGrab.grab(bbox=(self.x1, self.y1, self.x2, self.y2))
                img = ImageOps.grayscale(img)

                new_extracted_text = pytesseract.image_to_string(img, lang=self.image_lang_code).strip()
                new_extracted_text = " ".join(new_extracted_text.split())
                print(f"EXTRACTED TEXT: [{new_extracted_text}]")

                if len(new_extracted_text) < 2 or len(new_extracted_text) > 4999:
                    self._empty_frames += 1
                    if self.current_extracted_text and self._empty_frames >= 3:
                        self.current_extracted_text = ""
                        self.text_translated.emit("")
                    continue

                self._empty_frames = 0

                if self.current_extracted_text != new_extracted_text and new_extracted_text:
                    print(f"Translating: [{new_extracted_text}] of len[{len(new_extracted_text)}]")
                    print(self.img_lang, self.trans_lang)
                    try:
                        translated_text = self._translate_text(new_extracted_text)
                        print(f"TRANSLATED TEXT: [{translated_text}]")
                    except Exception as e:
                        print(f"{self.translator_engine} error: {e}")
                        continue

                    self.current_extracted_text = new_extracted_text
                    self.text_translated.emit(translated_text)
                    if self.is_text2speech_enabled:
                        print('🔊')
                        self.engine = QTextToSpeech(QTextToSpeech.availableEngines()[0])
                        self.engine.setLocale(get_locale(self.trans_lang_code))
                        self.engine.say(translated_text)
            finally:
                mutex.unlock()
            time.sleep(0.25)


class MyWidget(QtWidgets.QWidget):
    def __init__(self):
        super().__init__()
        screen_width, screen_height = pyautogui.size()
        self.setGeometry(0, 0, screen_width, screen_height)
        self.setWindowTitle(' ')
        self.begin = QtCore.QPoint()
        self.end = QtCore.QPoint()
        self.setWindowOpacity(0.3)
        self.setWindowFlags(QtCore.Qt.WindowType.FramelessWindowHint)
        self.show()

    def paintEvent(self, event):
        qp = QtGui.QPainter(self)
        qp.setPen(QtGui.QPen(QtGui.QColor('black'), 3))
        qp.setBrush(QtGui.QColor(128, 128, 255, 128))
        qp.drawRect(QtCore.QRect(self.begin, self.end))

    def mousePressEvent(self, event):
        self.begin = event.pos()
        self.end = self.begin
        self.update()

    def mouseMoveEvent(self, event):
        self.end = event.pos()
        self.update()

    def mouseReleaseEvent(self, event):
        self.close()

    def closeEvent(self, event):
        QtWidgets.QApplication.setOverrideCursor(
            QtGui.QCursor(QtCore.Qt.CursorShape.ArrowCursor)
        )


if __name__ == '__main__':
    app = QtWidgets.QApplication([""])
    window = MyWidget()
    QtWidgets.QApplication.setOverrideCursor(
        QtGui.QCursor(QtCore.Qt.CursorShape.CrossCursor)
    )
    window.show()
    app.aboutToQuit.connect(app.deleteLater)
    app.exec()
