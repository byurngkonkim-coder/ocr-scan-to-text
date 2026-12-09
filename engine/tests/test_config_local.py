"""PC마다 다른 값(batch_input_dir)은 git 공유 config.json 이 아니라 config.local.json 에 저장된다.

Regression: 2026-12-09 — 두 PC 가 config.json 의 batch_input_dir 에 각자 절대경로를 써서
한쪽이 바꿀 때마다 다른 PC 의 git pull 이 막혔다.
"""
import json

from core import config


def _setup(tmp_path, monkeypatch, shared: dict):
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps(shared), encoding="utf-8")
    monkeypatch.setattr(config, "_CONFIG_FILE", cfg)
    return cfg, tmp_path / "config.local.json"


def test_save_puts_pc_path_in_local_file(tmp_path, monkeypatch):
    cfg, local = _setup(tmp_path, monkeypatch, {"default_format": "txt"})
    config.save({"batch_input_dir": "D:/pc/books"})
    assert "batch_input_dir" not in json.loads(cfg.read_text(encoding="utf-8"))
    assert json.loads(local.read_text(encoding="utf-8")) == {"batch_input_dir": "D:/pc/books"}
    assert config.load()["batch_input_dir"] == "D:/pc/books"


def test_legacy_shared_value_moves_on_next_save(tmp_path, monkeypatch):
    cfg, local = _setup(tmp_path, monkeypatch, {"batch_input_dir": "C:/old"})
    assert config.load()["batch_input_dir"] == "C:/old"  # 옮기기 전에도 읽힌다
    config.save({"default_format": "md"})
    assert "batch_input_dir" not in json.loads(cfg.read_text(encoding="utf-8"))
    assert json.loads(local.read_text(encoding="utf-8"))["batch_input_dir"] == "C:/old"


def test_local_file_wins_over_shared(tmp_path, monkeypatch):
    cfg, local = _setup(tmp_path, monkeypatch, {"batch_input_dir": "C:/other-pc"})
    local.write_text(json.dumps({"batch_input_dir": "D:/this-pc"}), encoding="utf-8")
    assert config.load()["batch_input_dir"] == "D:/this-pc"
