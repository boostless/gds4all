# pyinstaller packaging/gds4all.spec
import os

from PyInstaller.utils.hooks import collect_submodules

root = os.path.dirname(SPECPATH)

a = Analysis(
    [os.path.join(root, 'gui.py')],
    pathex=[root],
    datas=[
        (os.path.join(root, 'decrypted_xef'), 'decrypted_xef'),
        (os.path.join(root, 'Lut'), 'Lut'),
        (os.path.join(root, 'ui', 'assets'), os.path.join('ui', 'assets')),
        (os.path.join(root, 'packaging', 'THIRD-PARTY.txt'), '.'),
    ],
    hiddenimports=collect_submodules('gkbus.device'),
    excludes=['tkinter', 'pytest'],
)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, exclude_binaries=True, name='gds4all', console=False,
          icon=os.path.join(root, 'ui', 'assets', 'icon.ico'), upx=False)
coll = COLLECT(exe, a.binaries, a.datas, name='gds4all', upx=False)
