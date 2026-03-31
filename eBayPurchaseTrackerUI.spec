# PyInstaller spec for eBay Purchase Tracker Windows UI
# Run: pyinstaller eBayPurchaseTrackerUI.spec

# -*- mode: python ; coding: utf-8 -*-
import os
import sys

block_cipher = None

# Hidden imports so PyInstaller includes all dependencies (dynamic imports used by ui.py)
hidden_imports = [
    'config',
    'dotenv',
    'auth',
    'auth.ebay_login',
    'scraper',
    'scraper.orders',
    'scraper.sales',
    'services',
    'services.sheets_sync',
    'utils',
    'utils.logger',
    'utils.helpers',
    'utils.constants',
    'playwright',
    'playwright.sync_api',
    'playwright._impl._sync_api',
    'google.oauth2.service_account',
    'googleapiclient',
    'googleapiclient.discovery',
    'requests',
    'json',
    'threading',
    'pathlib',
]

# Optional: bundle Playwright Chromium so the app works without installing it separately.
# Build script runs: set PLAYWRIGHT_BROWSERS_PATH=.\browser && playwright install chromium
_browser_src = os.path.join(os.getcwd(), 'browser')
datas_browser = [(_browser_src, 'browser')] if os.path.isdir(_browser_src) else []

a = Analysis(
    ['ui.py'],
    pathex=[],
    binaries=[],
    datas=list(datas_browser),
    hiddenimports=hidden_imports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.zipfiles,
    a.datas,
    [],
    name='eBayPurchaseTrackerUI',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,  # Windowed app, no console
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
