"""Open only this application's fixed directory, never a caller-supplied path."""
import os

from .config import ROOT


def project_info():
    return dict(path=str(ROOT), uri=ROOT.as_uri())


def open_project_folder():
    if os.name != 'nt':
        raise RuntimeError('Открытие папки доступно на Windows-ПК с сервером.')
    os.startfile(str(ROOT))
    return dict(opened=True, **project_info())
