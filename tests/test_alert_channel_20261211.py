"""GÖREV 2026-12-10/11 AŞAMA (c) — ALARM KANALI VE CANLI FAZ DURMA
KURALI TESTLERİ.

Kapsam (v2 talimat §2/c): monitor CRITICAL olduğunda operatöre bildirim
giden e-posta kanalı (deploy/canary_monitor.py: load_alert_env/send_alert)
ve canlı faz durma kuralının İKİ yönü:

  1. MONİTÖR TARAFI (burada test edilir): CRITICAL → safe_stop YALNIZ
     yeni girişleri durdurur (pause + entry-auth revoke) VE alarm
     gönderilir; --check-only'de hiçbiri yapılmaz. Alarm gönderilemezse
     ana akış BOZULMAZ (durdurma zaten yapıldı) — hata kayda düşer.
  2. BOT TARAFI (mevcut suit, referans): entry_paused=1 yalnız ENTRY'yi
     bloklar; risk_tick/marks/koruma emirleri/SAFE_EXIT/HALT bağımsız
     sürer — tests/test_blok30_entry_pause.py (33 test: özellikle
     test_13_14_risk_tick_and_marks_continue, test_18_pause_alone_does_
     not_close_position, test_19_protection_orders_maintained_not_
     canceled, test_15_safe_exit_minus_5_while_paused).

Güvenlik sözleşmeleri (burada kanıtlanır):
  - alert.env kimlik bilgisi monitor tarafından SADECE okunur; eksik/
    boş anahtar → kanal pasif (None) — uydurma gönderim YOK.
  - send_alert hatası yalnız İSTİSNA SINIFI adı döner — SMTP kimliği
    (kullanıcı/parça) hata dizisinde ASLA yok.
  - Alarm gövdesi "Pozisyon/stop/exit akışına DOKUNULMADI" sözleşmesini
    içerir (operatörün yanlış kritik-öncelik eylem yapmasını önler).

Test izolasyonu (v2 §4): tüm yollar tmp_path altında; canlı yol reddi
(CANARY_MONITOR_* env'leri tmp'e yönlendirilir ve üretim öneklerine
işaret etmediği doğrulanır). Ağ YOK — smtplib gerçek modülü üzerinde
monkeypatch; gerçek SMTP/sunucu YOK.
"""
import importlib.util
import json
import os
import smtplib
import subprocess
import sys
import time

import pytest

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LIVE_PREFIXES = ("/var/lib/futures-canary", "/opt/futures-canary",
                 "/var/log/futures-canary", "/opt/futures-canary-monitor")

_ENV_KEYS = ("CANARY_MONITOR_REPO", "CANARY_MONITOR_DB",
             "CANARY_MONITOR_BRAIN_DB", "CANARY_MONITOR_LOG_DIR",
             "CANARY_MONITOR_BASELINE", "CANARY_MONITOR_LOCK",
             "CANARY_MONITOR_ALERT_ENV", "CANARY_MONITOR_BOT_LOG",
             "CANARY_RELEASE_MANIFEST")

ALERT_KEYS = ("ALERT_SMTP_HOST", "ALERT_SMTP_PORT", "ALERT_SMTP_USER",
              "ALERT_SMTP_PASS", "ALERT_TO")


def _load_by_path(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def _make_git_repo(d):
    r = subprocess.run(["git", "init", "-q", str(d)], capture_output=True)
    assert r.returncode == 0, r.stderr
    (d / "README.md").write_text("test\n")
    subprocess.run(["git", "-C", str(d), "add", "README.md"],
                   capture_output=True, check=True)
    subprocess.run(["git", "-C", str(d), "-c", "user.email=t@t",
                    "-c", "user.name=t", "commit", "-q", "-m", "init"],
                   capture_output=True, check=True)
    head = subprocess.run(["git", "-C", str(d), "rev-parse", "HEAD"],
                          capture_output=True, text=True, check=True)
    return head.stdout.strip()


@pytest.fixture()
def env(tmp_path, monkeypatch):
    """Monitor env'i tmp'e yönlendir + modülü yükle + CANLI YOL REDDİ."""
    repo = tmp_path / "repo"
    repo.mkdir()
    head = _make_git_repo(repo)
    logdir = tmp_path / "monitor"
    logdir.mkdir()
    paths = {
        "CANARY_MONITOR_REPO": str(repo),
        "CANARY_MONITOR_DB": str(tmp_path / "canary_live.db"),
        "CANARY_MONITOR_BRAIN_DB": str(tmp_path / "brain.db"),
        "CANARY_MONITOR_LOG_DIR": str(logdir),
        "CANARY_MONITOR_BASELINE": str(tmp_path / "baseline.json"),
        "CANARY_MONITOR_LOCK": str(logdir / "monitor.lock"),
        "CANARY_MONITOR_ALERT_ENV": str(tmp_path / "alert.env"),
        "CANARY_MONITOR_BOT_LOG": str(tmp_path / "live_orders.jsonl"),
        "CANARY_RELEASE_MANIFEST": str(tmp_path / "release_manifest.json"),
    }
    for k, v in paths.items():
        monkeypatch.setenv(k, v)
    for k in _ENV_KEYS:
        assert not str(os.environ[k]).startswith(LIVE_PREFIXES), \
            f"test canlı yola işaret ediyor: {k}={os.environ[k]}"
    # release_manifest kanonik adla (monitor'ün import'u aynı nesneyi
    # bulur) + monitor kendi test adıyla
    _load_by_path("release_manifest",
                  os.path.join(_REPO_ROOT, "deploy",
                               "release_manifest.py"))
    cm = _load_by_path("canary_monitor_test_alert",
                       os.path.join(_REPO_ROOT, "deploy",
                                    "canary_monitor.py"))
    return {"cm": cm, "repo": repo, "head": head,
            "tmp": tmp_path, "logdir": logdir}


def _write_alert_env(tmp, keys_override=None):
    """Geçerli (veya kasıtlı eksik) alert.env yaz."""
    vals = {"ALERT_SMTP_HOST": "smtp.test", "ALERT_SMTP_PORT": "587",
            "ALERT_SMTP_USER": "user@test", "ALERT_SMTP_PASS": "secret-x",
            "ALERT_TO": "op@test"}
    vals.update(keys_override or {})
    lines = ["# operatör doldurur", ""]
    for k in ALERT_KEYS:
        if k in vals and vals[k] is not None:
            lines.append(f"{k}={vals[k]}")
    (tmp / "alert.env").write_text("\n".join(lines) + "\n")


def _make_db(path):
    """run_checks'in alert:kanal'a ulaşması için minimal canlı DB."""
    import sqlite3
    con = sqlite3.connect(str(path))
    con.executescript("""
    CREATE TABLE live_state (key TEXT PRIMARY KEY, value TEXT);
    CREATE TABLE marks (symbol TEXT PRIMARY KEY, mark_px REAL, ts INTEGER);
    CREATE TABLE positions (pos_id INTEGER, symbol TEXT, direction INTEGER,
                            units REAL, entry_px REAL, status TEXT,
                            stop_risk_usdt REAL);
    CREATE TABLE live_positions (pos_id INTEGER, protection_status TEXT,
                                 exit_status TEXT);
    CREATE TABLE live_orders (client_id TEXT, kind TEXT, symbol TEXT,
                              status TEXT, updated_ts INTEGER);
    CREATE TABLE entry_auth_state (authorized INTEGER,
                                   process_instance TEXT,
                                   expires_at_ms INTEGER,
                                   issued_at_ms INTEGER);
    """)
    con.commit()
    con.close()


# ---- alert.env yükleme (kanal aktiflik kapısı) ----------------------------

class TestLoadAlertEnv:
    def test_missing_file_channel_inactive(self, env):
        """alert.env YOK → None — uydurma gönderim/fake-success YOK."""
        assert env["cm"].load_alert_env() is None

    def test_incomplete_keys_inactive(self, env):
        _write_alert_env(env["tmp"], {"ALERT_SMTP_PASS": None})
        assert env["cm"].load_alert_env() is None

    def test_empty_value_inactive(self, env):
        _write_alert_env(env["tmp"], {"ALERT_TO": ""})
        assert env["cm"].load_alert_env() is None

    def test_complete_env_loaded(self, env):
        _write_alert_env(env["tmp"])
        cfg = env["cm"].load_alert_env()
        assert cfg is not None and set(cfg) == set(ALERT_KEYS)
        assert cfg["ALERT_SMTP_HOST"] == "smtp.test"

    def test_check_alert_kanal_status(self, env):
        """'alert:kanal' denetimi: env tamam → OK; eksik → UNKNOWN/INACTIVE."""
        cm = env["cm"]
        _make_db(env["tmp"] / "canary_live.db")   # db:state CRIT'siz akış
        ck = cm.Check()
        cm.run_checks(ck, int(time.time() * 1000))
        row = [r for r in ck.results if r[0] == "alert:kanal"][0]
        assert row[1] == "UNKNOWN" and "INACTIVE" in row[2]
        _write_alert_env(env["tmp"])
        ck2 = cm.Check()
        cm.run_checks(ck2, int(time.time() * 1000))
        row2 = [r for r in ck2.results if r[0] == "alert:kanal"][0]
        assert row2[1] == "OK"


# ---- send_alert (SMTP gönderimi — monkeypatch, ağ YOK) --------------------

class _FakeSMTP:
    """Bağlam yöneticili sahte SMTP — çağrıları kaydeder, mesajı saklar."""

    sent_messages = []
    calls = []
    fail_with = None

    def __init__(self, host, port, timeout=None):
        self.host, self.port = host, port
        self.msg = None

    def __enter__(self):
        _FakeSMTP.calls.append(("connect", self.host, self.port))
        return self

    def __exit__(self, *a):
        return False

    def starttls(self):
        _FakeSMTP.calls.append(("starttls",))

    def login(self, user, pw):
        _FakeSMTP.calls.append(("login", user))
        if _FakeSMTP.fail_with is not None:
            raise _FakeSMTP.fail_with

    def send_message(self, msg):
        _FakeSMTP.sent_messages.append(msg)
        _FakeSMTP.calls.append(("send_message",))


@pytest.fixture()
def fake_smtp(monkeypatch):
    _FakeSMTP.sent_messages = []
    _FakeSMTP.calls = []
    _FakeSMTP.fail_with = None
    monkeypatch.setattr(smtplib, "SMTP", _FakeSMTP)
    return _FakeSMTP


class TestSendAlert:
    def test_success_sends_and_returns_sent(self, env, fake_smtp):
        _write_alert_env(env["tmp"])
        cfg = env["cm"].load_alert_env()
        r = env["cm"].send_alert(cfg, "[CANARY] TEST", "gövde")
        assert r == {"sent": True, "err": None}
        # starttls + login + send_message sırası
        kinds = [c[0] for c in fake_smtp.calls]
        assert kinds == ["connect", "starttls", "login", "send_message"]
        msg = fake_smtp.sent_messages[0]
        assert msg["Subject"] == "[CANARY] TEST"
        assert msg["From"] == "user@test" and msg["To"] == "op@test"

    def test_failure_returns_exception_class_only_no_secret(self, env,
                                                            fake_smtp):
        """SMTP hatası → yalnız istisna SINIF adı; kimlik/parça YOK."""
        _write_alert_env(env["tmp"])
        fake_smtp.fail_with = smtplib.SMTPAuthenticationError(
            535, b"auth failed for user@test with secret-x detail")
        cfg = env["cm"].load_alert_env()
        r = env["cm"].send_alert(cfg, "[CANARY] TEST", "gövde")
        assert r["sent"] is False
        assert r["err"] == "SMTPAuthenticationError"
        # hata dizisinde kimlik bilgisi parçası ASLA yok
        assert "secret-x" not in json.dumps(r)
        assert "user@test" not in r["err"]


# ---- karar akışı: CRITICAL → durdurma + alarm; --check-only → hiçbiri -----

def _main_with(env, monkeypatch, argv, check_rows, alert_active,
               alert_result=None):
    """run_checks/safe_stop/send_alert sahteleriyle main() çalıştır."""
    cm = env["cm"]
    calls = {"safe_stop": [], "alert": []}

    def fake_run_checks(ck, now_ms):
        for row in check_rows:
            ck.results.append(tuple(row))
        return {}

    def fake_safe_stop(run_id, crits, now_ms):
        calls["safe_stop"].append([c[0] for c in crits])
        return [{"cmd": "pause", "rc": 0, "out": ""},
                {"cmd": "revoke", "rc": 0, "out": ""}]

    def fake_send_alert(cfg, subject, body):
        calls["alert"].append({"subject": subject, "body": body,
                               "cfg_keys": sorted(cfg)})
        return alert_result or {"sent": True, "err": None}

    if alert_active:
        _write_alert_env(env["tmp"])
    else:
        # alert.env YOK (kanal pasif)
        pass
    monkeypatch.setattr(cm, "run_checks", fake_run_checks)
    monkeypatch.setattr(cm, "safe_stop", fake_safe_stop)
    monkeypatch.setattr(cm, "send_alert", fake_send_alert)
    monkeypatch.setattr(sys, "argv", ["canary_monitor.py"] + argv)
    rc = cm.main()
    events = [json.loads(l) for l in
              (env["logdir"] / "events.jsonl").read_text().splitlines()]
    return rc, calls, events[-1]


CRIT_ROWS = [("service:test", "OK", ""),
             ("git:commit", "CRIT", "beklenmeyen commit xyz")]
OK_ROWS = [("service:test", "OK", ""),
           ("git:commit", "OK", "abc123")]


class TestCriticalAlertFlow:
    def test_critical_action_mode_sends_alert(self, env, monkeypatch):
        """CRITICAL + eylem modu + kanal aktif → alarm GİDER; gövdede
        kritik kontroller + 'pozisyon/stop/exit'e dokunulmadı' sözü."""
        rc, calls, rec = _main_with(env, monkeypatch, ["--json"],
                                    CRIT_ROWS, alert_active=True)
        assert rc == 2
        assert calls["safe_stop"] == [["git:commit"]]
        assert len(calls["alert"]) == 1
        a = calls["alert"][0]
        assert "CRITICAL" in a["subject"]
        assert "git:commit" in a["body"]
        assert "beklenmeyen commit xyz" in a["body"]
        assert "Pozisyon/stop/exit akışına DOKUNULMADI" in a["body"]
        assert rec["alert"] == {"sent": True, "err": None}

    def test_check_only_no_alert_no_stop(self, env, monkeypatch):
        """--check-only: CRITICAL olsa bile durdurma VE alarm YOK (v2 §4)."""
        rc, calls, rec = _main_with(env, monkeypatch,
                                    ["--json", "--check-only"],
                                    CRIT_ROWS, alert_active=True)
        assert rc == 2
        assert calls["safe_stop"] == [] and calls["alert"] == []
        assert rec["alert"] is None and rec["actions"] == []

    def test_channel_inactive_no_alert_flow_unbroken(self, env, monkeypatch):
        """alert.env YOK → alarm denenmez; durdurma YİNE yapılır."""
        rc, calls, rec = _main_with(env, monkeypatch, ["--json"],
                                    CRIT_ROWS, alert_active=False)
        assert rc == 2
        assert calls["safe_stop"] == [["git:commit"]]
        assert calls["alert"] == [] and rec["alert"] is None

    def test_alert_failure_does_not_break_flow(self, env, monkeypatch):
        """SMTP gönderilemedi → rc/akış DEĞİŞMEZ; hata kayda yazılır."""
        rc, calls, rec = _main_with(
            env, monkeypatch, ["--json"], CRIT_ROWS, alert_active=True,
            alert_result={"sent": False, "err": "SMTPException"})
        assert rc == 2
        assert len(calls["safe_stop"]) == 1
        assert rec["alert"] == {"sent": False, "err": "SMTPException"}

    def test_healthy_no_alert(self, env, monkeypatch):
        rc, calls, rec = _main_with(env, monkeypatch, ["--json"],
                                    OK_ROWS, alert_active=True)
        assert rc == 0
        assert calls["safe_stop"] == [] and calls["alert"] == []

    def test_alert_never_carries_credentials(self, env, monkeypatch):
        """Olay kaydı (events.jsonl) alarm kimliği TAŞIMAZ — yalnız
        sent/err özeti; send_alert cfg'si kayda yazılmaz."""
        rc, calls, rec = _main_with(env, monkeypatch, ["--json"],
                                    CRIT_ROWS, alert_active=True)
        raw = (env["logdir"] / "events.jsonl").read_text()
        assert "secret-x" not in raw and "user@test" not in raw
        assert set(rec["alert"]) == {"sent", "err"}
