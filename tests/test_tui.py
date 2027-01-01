"""Drives the full-screen app with real key presses, without a terminal."""

import asyncio
from pathlib import Path

import pytest
from textual.widgets import Input

from src.terminal import PALETTES, Session, by_folder, in_review, ready
from src.tui import FluxSortApp, PickCategory, PickFolder, TextDialog


@pytest.fixture
def folder(tmp_path):
    root = tmp_path / 'inbox'
    root.mkdir()
    for name, content in {'bill.pdf': b'%PDF-1.7', 'notes.txt': b'hello', 'tool.py': b'print()',
                          'odd [bold].pdf': b'%PDF-1.7', 'mystery.qqq': b'???'}.items():
        (root / name).write_bytes(content)
    return root.resolve()


@pytest.fixture
def session(tmp_path):
    return Session(tmp_path / 'config')


async def settle(app, pilot):
    for _ in range(400):
        await pilot.pause(0.02)
        if not app.busy:
            return await pilot.pause()
    raise AssertionError(f'still busy: {app.busy}')


def files(root):
    return sorted(str(path.relative_to(root)) for path in root.rglob('*')
                  if path.is_file() and not path.name.startswith('.fluxsort'))


def select(app, name):
    for index, row in enumerate(app.rows.rows):
        if row.kind == 'file' and Path(row.data['source']).name == name:
            return app.rows.move_to(index)
    raise AssertionError(f'{name} is not listed')


async def test_apply_then_undo_restores_every_file(folder, session):
    before = files(folder)
    app = FluxSortApp(session, folder)
    async with app.run_test(size=(120, 34)) as pilot:
        await settle(app, pilot)
        assert files(folder) == before
        await pilot.press('a')
        assert isinstance(app.screen, TextDialog)
        assert files(folder) == before
        await pilot.press('enter')
        await settle(app, pilot)
        assert (folder / 'Documents' / 'bill.pdf').is_file()
        assert (folder / 'mystery.qqq').is_file()
        await pilot.press('u')
        await settle(app, pilot)
        await pilot.press('enter')
        await settle(app, pilot)
        assert files(folder) == before


async def test_declining_the_confirmation_moves_nothing(folder, session):
    before = files(folder)
    app = FluxSortApp(session, folder)
    async with app.run_test(size=(120, 34)) as pilot:
        await settle(app, pilot)
        await pilot.press('a', 'escape')
        await settle(app, pilot)
        assert files(folder) == before
        assert not list(folder.glob('.fluxsort*'))


async def test_toggle_review_and_new_folder_shape_the_plan(folder, session):
    app = FluxSortApp(session, folder)
    async with app.run_test(size=(120, 34)) as pilot:
        await settle(app, pilot)
        total = len(ready(app.plan))
        select(app, 'bill.pdf')
        await pilot.press('space')
        assert len(ready(app.plan)) == total - 1
        assert app.rows.current.data['source'] != str(folder / 'bill.pdf')  # Moves on to the next file.

        await pilot.press('2', 'enter')
        assert isinstance(app.screen, PickCategory)
        await pilot.press(*'Dumps', 'enter')
        await pilot.pause()
        assert not in_review(app.plan)
        assert len(by_folder(ready(app.plan))['Dumps']) == 1

        await pilot.press('a', 'enter')
        await settle(app, pilot)
        assert (folder / 'Dumps' / 'mystery.qqq').is_file()
        assert (folder / 'bill.pdf').is_file()


async def test_invalid_new_folder_name_is_explained_not_accepted(folder, session):
    app = FluxSortApp(session, folder)
    async with app.run_test(size=(120, 34)) as pilot:
        await settle(app, pilot)
        select(app, 'odd [bold].pdf')  # Brackets must not be read as markup.
        await pilot.press('c')
        await pilot.press('full_stop', 'full_stop', 'slash', 'x', 'enter')
        assert isinstance(app.screen, PickCategory)
        await pilot.press('escape')
        assert all(move['category'] != '../x' for move in app.plan['moves'])


async def test_keys_still_work_while_the_list_is_empty(tmp_path, session):
    root = tmp_path / 'empty'
    root.mkdir()
    app = FluxSortApp(session, root)
    async with app.run_test(size=(120, 34)) as pilot:
        await settle(app, pilot)
        assert app.rows.has_focus
        await pilot.press('4')
        assert app.view == 'settings'


async def test_filter_narrows_and_escape_clears(folder, session):
    app = FluxSortApp(session, folder)
    async with app.run_test(size=(120, 34)) as pilot:
        await settle(app, pilot)
        everything = len(app.rows.rows)
        await pilot.press('slash', *'bill')
        await pilot.pause()
        assert [row.kind for row in app.rows.rows] == ['group', 'file']
        await pilot.press('escape')
        await pilot.pause()
        assert len(app.rows.rows) == everything


async def test_folder_picker_walks_and_opens(folder, session, monkeypatch):
    monkeypatch.chdir(folder.parent)
    app = FluxSortApp(session)
    async with app.run_test(size=(120, 34)) as pilot:
        await pilot.pause()
        assert isinstance(app.screen, PickFolder)
        await pilot.press(*'inb', 'tab')
        await pilot.pause()
        assert app.screen.query_one(Input).value.rstrip('/\\').endswith('inbox')
        await pilot.press('enter')
        await settle(app, pilot)
        assert app.folder == folder


async def test_settings_and_theme_are_remembered(folder, session, tmp_path):
    app = FluxSortApp(session, folder)
    async with app.run_test(size=(120, 34)) as pilot:
        await settle(app, pilot)
        await pilot.press('4', 'enter')
        await settle(app, pilot)
        await pilot.press('t')
    again = Session(tmp_path / 'config')
    assert again.options['preset'] == 'detailed'
    assert again.theme == list(PALETTES)[1]
    # The desktop app validates this section strictly and must still accept it.
    from src.desktop_api import Settings
    assert Settings.model_validate(again.manager.get_config().desktop).preset == 'detailed'


@pytest.mark.parametrize('no_color', [False, True])
@pytest.mark.parametrize('size', [(140, 40), (72, 20), (40, 12), (10, 4)])
async def test_every_view_draws_at_any_size(folder, session, size, no_color, monkeypatch):
    if no_color:
        monkeypatch.setenv('NO_COLOR', '1')
    app = FluxSortApp(session, folder, ascii_only=no_color)
    async with app.run_test(size=size) as pilot:
        await settle(app, pilot)
        for key in ('2', '3', '4', 'question_mark', 'escape', '1', 'j', 'left', 'right', 'o', 'escape'):
            await pilot.press(key)
        await pilot.pause()


async def test_quitting_mid_move_finishes_the_file_in_flight(folder, session, monkeypatch):
    app = FluxSortApp(session, folder)
    real = session.apply

    def slow(plan, progress, cancel):
        cancel.wait(5)
        return real(plan, progress, None)

    monkeypatch.setattr(session, 'apply', slow)
    async with app.run_test(size=(120, 34)) as pilot:
        await settle(app, pilot)
        await pilot.press('a', 'enter', 'q')
        for _ in range(200):
            await asyncio.sleep(0.02)
            if (folder / 'Documents' / 'notes.txt').exists() and not app.busy:
                break
    assert app.leaving
    assert Session.history(folder)[0]['status'] == 'completed'
