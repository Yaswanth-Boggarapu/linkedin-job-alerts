import notion_check
import notion_source


def stub(monkeypatch, status, rows, keys):
    def applied_keys(timeout=30):
        notion_source.status = status
        notion_source.row_count = rows
        return keys

    monkeypatch.setattr(notion_source, "applied_keys", applied_keys)


def test_check_prints_counts_only(monkeypatch, capsys):
    stub(monkeypatch, "ok", 108, {"role:acme|ai engineer", "123456"})
    assert notion_check.main() == 0
    assert capsys.readouterr().out == (
        "Notion status: ok\nRows: 108\nMatch keys: 2\n")


def test_check_failure_prints_code_only_and_exits_1(monkeypatch, capsys):
    stub(monkeypatch, "failed (HTTP 404 object_not_found)", 0, set())
    assert notion_check.main() == 1
    out = capsys.readouterr().out
    assert out == ("Notion status: failed (HTTP 404 object_not_found)\n"
                   "Rows: 0\nMatch keys: 0\n")


def test_check_off_exits_1(monkeypatch, capsys):
    stub(monkeypatch, "off", 0, set())
    assert notion_check.main() == 1
    assert "Notion status: off" in capsys.readouterr().out
