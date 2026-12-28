"""Draws the icon: an OBD connector with a pulse running through it. Writes ui/assets/icon.ico and icon.png.

Run it again after changing the drawing: python packaging/make_icon.py
"""
import os
import struct

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QRectF
from PySide6.QtGui import QGuiApplication, QImage, QPainter
from PySide6.QtSvg import QSvgRenderer

ASSETS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'ui', 'assets')

BACKGROUND = '''<defs><linearGradient id="g" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#2a78dc"/>
<stop offset="1" stop-color="#144a96"/></linearGradient></defs><rect x="8" y="8" width="240" height="240" rx="52" fill="url(#g)"/>'''
LARGE = BACKGROUND + '''
<path d="M52 72 H204 a14 14 0 0 1 13.6 17.4 L198 170 a18 18 0 0 1 -17.5 13.7 H75.5 A18 18 0 0 1 58 170 L38.4 89.400 A14 14 0 0 1 52 72 Z"
 fill="none" stroke="#ffffff" stroke-width="13" stroke-linejoin="round"/>
<path d="M66 131 H98 L113 101 L137 158 L152 131 H190" fill="none" stroke="#ffd257" stroke-width="13" stroke-linecap="round" stroke-linejoin="round"/>'''
#: for 16 to 24 pixels: the same with less in it
SMALL = BACKGROUND + '''
<path d="M40 66 H216 L190 190 H66 Z" fill="none" stroke="#ffffff" stroke-width="22" stroke-linejoin="round"/>
<path d="M84 130 H108 L128 104 L146 152 L160 130 H174" fill="none" stroke="#ffd257" stroke-width="20" stroke-linecap="round" stroke-linejoin="round"/>'''


def draw(size: int) -> QImage:
    body = SMALL if size <= 24 else LARGE
    svg = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 256 256">{}</svg>'.format(body)
    image = QImage(size, size, QImage.Format.Format_ARGB32)
    image.fill(0)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    QSvgRenderer(QByteArray(svg.encode())).render(painter, QRectF(0, 0, size, size))
    painter.end()
    return image


def png(image: QImage) -> bytes:
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, 'PNG')
    return bytes(data)


def main() -> None:
    app = QGuiApplication([])
    images = [(size, png(draw(size))) for size in (16, 20, 24, 32, 40, 48, 64, 128, 256)]
    offset = 6 + 16 * len(images)
    directory, content = struct.pack('<HHH', 0, 1, len(images)), b''
    for size, data in images:
        directory += struct.pack('<BBBBHHII', size % 256, size % 256, 0, 0, 1, 32, len(data), offset + len(content))
        content += data
    with open(os.path.join(ASSETS, 'icon.ico'), 'wb') as f:
        f.write(directory + content)
    draw(256).save(os.path.join(ASSETS, 'icon.png'))
    del app


if __name__ == '__main__':
    main()
