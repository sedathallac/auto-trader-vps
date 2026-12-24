"""GÖREV 2026-12-10/11 (P0-A/P0-B) — RELEASE MANİFESTİ + MONİTOR SÜRÜM
KİMLİĞİ TESTLERİ.

P0-A kök nedeni: VPS monitörü beklenen release commit'ini kaynak koddaki
SABİTTEN okuyordu (EXPECT_COMMIT=8f52527…). Her deploy'da sabit
güncellenmediğinden monitör GEÇERLİ release'i "beklenmeyen" bulup 15 dk'da
bir ENTRY_PAUSED + entry-auth revoke tetikliyordu (2026-12-10 d50fec2
deploy'unda kanıtlandı — Bölüm 1 raporunda 21× ENTRY_PAUSED canlı kanıtı).

Düzeltilen davranış (deploy/release_manifest.py + deploy/canary_monitor.py):
  - onaylı release commit'i TEK sürüm manifestinden (atomik yazım);
  - manifest yok/bozuk → git:commit CRIT (bilinmeyen commit ile AYNI
    güvenli davranış — tahmin ÜRETİLMEZ);
  - HEAD == manifest → OK; HEAD != manifest → CRIT (onaysız kod yasak);
  - runner:release — ÇALIŞAN sürecin RUNNER_START git_head'i de aynı
    manifeste karşı doğrulanır (monitor + CANARY aynı release kimliği).

P0-B (monitor re-pause / yetkilendirme):
  - sağlıklı release'te monitor safe_stop (pause+revoke) ÇAĞRILMAZ;
  - CRITICAL'ta yalnız YENİ GİRİŞLER durur (--check-only hiç durdurmaz);
  - safe_stop YALNIZ canary_control.py pause + entry-auth revoke çağırır
    (pozisyon/emir uçlarına ASLA dokunmaz);
  - auth:grant: grant yok → OK; ölü süreç örneği → CRIT; TTL dolmuş →
    CRIT; canlı örnek + geçerli TTL → OK.

Test izolasyonu (operatör talimatı v2 §4): tüm yollar tmp_path altına
yönlendirilir; modül yüklemesi SONRASI üretim yollarına (/var/lib/
futures-canary, /opt/futures-canary, /var/log/futures-canary*) işaret
EDEN alan varsa test PATLAR (canlı yol reddi). Gerçek Binance emri YOK;
ağ YOK (git/systemctl çağrıları yerel tmp repo ve bu makine üzerindedir).
"""
import importlib.util
import json
import os
import sqlite3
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
             "CANARY_MONITOR_BRAIN_CYCLE_LOG",
             "CANARY_MONITOR_RUNNER_STATE",
             "CANARY_RELEASE_MANIFEST")


def _load_by_path(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def _load_release_manifest():
    # kanonik adla yükle — monitor'ün `from release_manifest import …`
    # satırı AYNI modül nesnesini bulur (tek kaynak)
    return _load_by_path("release_manifest",
                         os.path.join(_REPO_ROOT, "deploy",
                                      "release_manifest.py"))


def _make_git_repo(d):
    """Bir commit'lik temiz git repo (HEAD 40-hex döner)."""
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
    """Monitor env'i tmp'e yönlendir + modülü yükleyip CANLI YOL REDDİ."""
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
        "CANARY_MONITOR_BRAIN_CYCLE_LOG":
            str(tmp_path / "brain_cycles.jsonl"),
        "CANARY_MONITOR_RUNNER_STATE":
            str(tmp_path / "runner_start.json"),
        "CANARY_RELEASE_MANIFEST": str(tmp_path / "release_manifest.json"),
    }
    for k, v in paths.items():
        monkeypatch.setenv(k, v)
    # canlı yol reddi: v2 §4 "test yapılandırması canlı yolları reddetsin"
    for k in _ENV_KEYS:
        assert not str(os.environ[k]).startswith(LIVE_PREFIXES), \
            f"test canlı yola işaret ediyor: {k}={os.environ[k]}"
    cm = _load_by_path("canary_monitor_test_p0",
                       os.path.join(_REPO_ROOT, "deploy",
                                    "canary_monitor.py"))
    rm = sys.modules["release_manifest"]
    return {"cm": cm, "rm": rm, "repo": repo, "head": head,
            "tmp": tmp_path, "logdir": logdir}


# ---- P0-A: release_manifest birimi ---------------------------------------

class TestReleaseManifest:
    def test_roundtrip_and_schema(self, env):
        rm = env["rm"]
        obj = rm.write_manifest_atomic(
            str(env["tmp"] / "m.json"), env["head"],
            release_label="test", deployed_by="pytest",
            source="test", now=1700000000)
        assert obj["release_commit"] == env["head"]
        got, reason = rm.expected_commit(str(env["tmp"] / "m.json"))
        assert got == env["head"] and reason is None
        # atomik yazım: kalıntı tmp dosyası KALMAZ
        leftovers = [p.name for p in (env["tmp"]).iterdir()
                     if p.name.startswith(".release_manifest.")]
        assert leftovers == []

    def test_missing_manifest_fail_closed(self, env):
        rm = env["rm"]
        got, reason = rm.expected_commit(str(env["tmp"] / "yok.json"))
        assert got is None and reason

    def test_corrupted_manifest_fail_closed(self, env):
        rm = env["rm"]
        p = env["tmp"] / "bozuk.json"
        p.write_text("{bu geçerli json değil")
        got, reason = rm.expected_commit(str(p))
        assert got is None and reason

    def test_wrong_version_rejected(self, env):
        rm = env["rm"]
        p = env["tmp"] / "surum.json"
        p.write_text(json.dumps(
            {"manifest_version": 99, "release_commit": env["head"]}))
        got, reason = rm.expected_commit(str(p))
        assert got is None and reason

    def test_bad_commit_rejected(self, env):
        rm = env["rm"]
        p = env["tmp"] / "commit.json"
        p.write_text(json.dumps(
            {"manifest_version": 1, "release_commit": "kısa"}))
        got, reason = rm.expected_commit(str(p))
        assert got is None and reason

    def test_verify_release_states(self, env):
        rm = env["rm"]
        m = str(env["tmp"] / "m.json")
        rm.write_manifest_atomic(m, env["head"])
        assert rm.verify_release(str(env["repo"]), m)[0] == "OK"
        # uyuşmayan: farklı geçerli commit yaz
        other = "f" * 40
        rm.write_manifest_atomic(m, other)
        assert rm.verify_release(str(env["repo"]), m)[0] == "CRIT"
        # manifest yok
        assert rm.verify_release(
            str(env["repo"]), str(env["tmp"] / "yok.json"))[0] == "CRIT"
        # repo yok → UNKNOWN
        assert rm.verify_release(
            str(env["tmp"] / "repo-yok"), m)[0] == "UNKNOWN"


# ---- P0-A: monitor git:commit / runner:release ---------------------------

def _run_checks(env):
    ck = env["cm"].Check()
    env["cm"].run_checks(ck, int(time.time() * 1000))
    return ck


def _find(ck, name):
    for r in ck.results:
        if r[0] == name:
            return r
    return None


class TestMonitorReleaseIdentity:
    def test_manifest_missing_crit(self, env):
        ck = _run_checks(env)
        r = _find(ck, "git:commit")
        assert r[1] == "CRIT" and "release manifesti yok/bozuk" in r[2]

    def test_manifest_corrupted_crit(self, env):
        env["rm"].write_manifest_atomic(
            env["tmp"] / "release_manifest.json", env["head"])
        # sonra boz (hash kapısı değil — dosya BÜTÜNLÜĞÜ testi)
        p = env["tmp"] / "release_manifest.json"
        p.write_text("{bozuk")
        ck = _run_checks(env)
        r = _find(ck, "git:commit")
        assert r[1] == "CRIT" and "release manifesti yok/bozuk" in r[2]

    def test_commit_mismatch_crit(self, env):
        env["rm"].write_manifest_atomic(
            env["tmp"] / "release_manifest.json", "a" * 40)
        ck = _run_checks(env)
        r = _find(ck, "git:commit")
        assert r[1] == "CRIT" and "beklenmeyen commit" in r[2]

    def test_commit_match_ok_and_no_crit_from_release_identity(self, env):
        env["rm"].write_manifest_atomic(
            env["tmp"] / "release_manifest.json", env["head"])
        (env["tmp"] / "live_orders.jsonl").write_text(json.dumps({
            "t": 1, "kind": "RUNNER_START", "git_head": env["head"]}) + "\n")
        ck = _run_checks(env)
        assert _find(ck, "git:commit")[1] == "OK"
        assert _find(ck, "runner:release")[1] == "OK"
        # sürüm kimliği kontrolleri KRİTİK ÜRETMEZ (re-pause kök nedeni
        # kapandı — sağlıklı release'te bu yoldan pause ÇIKMAZ)
        for name in ("git:commit", "runner:release", "git:tree"):
            assert _find(ck, name)[1] != "CRIT", name

    def test_runner_release_mismatch_crit(self, env):
        env["rm"].write_manifest_atomic(
            env["tmp"] / "release_manifest.json", env["head"])
        (env["tmp"] / "live_orders.jsonl").write_text(json.dumps({
            "t": 1, "kind": "RUNNER_START", "git_head": "b" * 40}) + "\n")
        ck = _run_checks(env)
        r = _find(ck, "runner:release")
        assert r[1] == "CRIT" and "restart gerekli" in r[2]

    def test_runner_release_missing_unknown(self, env):
        env["rm"].write_manifest_atomic(
            env["tmp"] / "release_manifest.json", env["head"])
        ck = _run_checks(env)
        assert _find(ck, "runner:release")[1] == "UNKNOWN"

    def test_bot_log_tail_only_recent_runner_start(self, env):
        # 512 KB pencere: ESKİ RUNNER_START (farklı commit) başa, YENİSİ
        # (doğru commit) sona → YENİ kayıt esas alınır
        env["rm"].write_manifest_atomic(
            env["tmp"] / "release_manifest.json", env["head"])
        old = json.dumps({"t": 1, "kind": "RUNNER_START",
                          "git_head": "c" * 40})
        pad = json.dumps({"t": 2, "kind": "NOISE", "x": "y" * 200})
        new = json.dumps({"t": 3, "kind": "RUNNER_START",
                          "git_head": env["head"]})
        (env["tmp"] / "live_orders.jsonl").write_text(
            (old + "\n" + (pad + "\n") * 100 + new + "\n"))
        ck = _run_checks(env)
        assert _find(ck, "runner:release")[1] == "OK"


# ---- P0-B: monitor karar akışı (safe-stop disiplini) ----------------------

def _main(env, monkeypatch, argv, check_result):
    cm = env["cm"]
    calls = []

    def fake_run_checks(ck, now_ms):
        for row in check_result:
            ck.results.append(tuple(row))
        return {}

    def fake_safe_stop(run_id, crits, now_ms):
        calls.append(("safe_stop", run_id,
                      [c[0] for c in crits]))
        return [{"cmd": "pause", "rc": 0, "out": ""},
                {"cmd": "revoke", "rc": 0, "out": ""}]

    monkeypatch.setattr(cm, "run_checks", fake_run_checks)
    monkeypatch.setattr(cm, "safe_stop", fake_safe_stop)
    monkeypatch.setattr(sys, "argv", ["canary_monitor.py"] + argv)
    rc = cm.main()
    events = [json.loads(l) for l in
              (env["logdir"] / "events.jsonl").read_text().splitlines()]
    return rc, calls, events[-1]


class TestMonitorSafeStopDiscipline:
    OK_ROWS = [("service:test", "OK", ""),
               ("git:commit", "OK", "abc123"),
               ("runner:release", "OK", "abc123")]
    CRIT_ROWS = [("service:test", "OK", ""),
                 ("git:commit", "CRIT", "beklenmeyen commit")]

    def test_healthy_no_safe_stop(self, env, monkeypatch):
        """P0-B regresyonu: sağlıklı release'te monitor pause ETMEZ."""
        rc, calls, rec = _main(env, monkeypatch, ["--json"], self.OK_ROWS)
        assert rc == 0 and calls == []
        assert rec["verdict"] == "HEALTHY"
        assert rec["actions"] == []

    def test_critical_safe_stops_entries_only(self, env, monkeypatch):
        rc, calls, rec = _main(env, monkeypatch, ["--json"], self.CRIT_ROWS)
        assert rc == 2 and len(calls) == 1
        assert "git:commit" in calls[0][2]
        # pause + revoke YAPILDI (safe_stop çağrıldı) — kayıtta görünür
        assert rec["verdict"] == "CRITICAL" and rec["actions"]

    def test_check_only_never_stops(self, env, monkeypatch):
        """--check-only: CRITICAL olsa bile durdurma YAPMAZ (v2 §4)."""
        rc, calls, rec = _main(env, monkeypatch, ["--json", "--check-only"],
                               self.CRIT_ROWS)
        assert rc == 2 and calls == []
        assert rec["check_only"] is True and rec["actions"] == []

    def test_safe_stop_only_pause_and_revoke(self, env, monkeypatch):
        """safe_stop YALNIZ canary_control.py pause/entry-auth revoke
        çağırır — pozisyon/emir/borsa uçlarına dokunmaz (§6/§7)."""
        cm = env["cm"]
        seen = []

        def fake_run(cmd, **kw):
            seen.append(cmd)
            return subprocess.CompletedProcess(
                cmd, 0, stdout="RESULT: OK", stderr="")

        monkeypatch.setattr(cm.subprocess, "run", fake_run)
        acts = cm.safe_stop("runid123", [("git:commit", "CRIT", "x")],
                            int(time.time() * 1000))
        assert len(acts) == 2
        # [venv_python, canary_control.py, pause|entry-auth, (revoke), ...]
        tools = [os.path.basename(c[1]) for c in seen]
        verbs = [c[2] for c in seen]
        assert tools == ["canary_control.py", "canary_control.py"]
        assert verbs == ["pause", "entry-auth"]
        assert "revoke" in seen[1]
        # iptal/pos kapat/borsa uçları YOK
        joined = " ".join(" ".join(c) for c in seen)
        for forbidden in ("cancel", "new_order", "algoOrder",
                          "fapi.binance.com", "order", "close"):
            assert forbidden not in joined.replace("entry-auth", "")


# ---- P0-B: auth:grant (TTL / süreç örneği) --------------------------------

def _dead_pid():
    p = subprocess.Popen(["/bin/true"])
    p.wait()
    return p.pid


def _make_db(path, auth_row=None):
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
    now = int(time.time() * 1000)
    con.execute("INSERT INTO marks VALUES ('BTCUSDT', 100.0, ?)", (now,))
    if auth_row:
        con.execute("INSERT INTO entry_auth_state VALUES (?,?,?,?)",
                    auth_row)
    con.commit()
    con.close()


class TestAuthGrantMonitorCheck:
    def _grant_status(self, env, auth_row):
        _make_db(env["tmp"] / "canary_live.db", auth_row)
        ck = _run_checks(env)
        return _find(ck, "auth:grant")

    def test_no_grant_ok(self, env):
        r = self._grant_status(env, None)
        assert r[1] == "OK" and "grant yok" in r[2]

    def test_dead_process_instance_crit(self, env):
        now = int(time.time() * 1000)
        r = self._grant_status(
            env, (1, f"{now}:{_dead_pid()}", now + 3600_000, now))
        assert r[1] == "CRIT" and "süreç ayakta=False" in r[2]

    def test_expired_ttl_crit(self, env):
        now = int(time.time() * 1000)
        r = self._grant_status(
            env, (1, f"{now}:{os.getpid()}", now - 1000, now))
        assert r[1] == "CRIT" and "TTL geçerli=False" in r[2]

    def test_live_instance_valid_ttl_ok(self, env):
        now = int(time.time() * 1000)
        r = self._grant_status(
            env, (1, f"{now}:{os.getpid()}", now + 3600_000, now))
        assert r[1] == "OK"


# ---- P1 (bağımsız kabul denetimi 2026-12-11): auth:live-phase -------------

class TestAuthLivePhaseMonitorCheck:
    """Grant AKTİFken canlı faz limit satırı YOKSA denetim görür:
    audit'te LIVE_PHASE_SET VAR → CRIT (silme/tahrif); hiç yok →
    WARN (canlı faz öncesi beklenen durum; safe_stop YOK). Satır varsa
    denetim hiç eklenmez."""

    def _setup_db(self, env, auth_row, *, limits_row=False,
                  audit_actions=()):
        _make_db(env["tmp"] / "canary_live.db", auth_row)
        con = sqlite3.connect(str(env["tmp"] / "canary_live.db"))
        con.execute("CREATE TABLE entry_auth_audit (action TEXT)")
        if limits_row:
            con.execute("CREATE TABLE live_phase_limits ("
                        "singleton INTEGER PRIMARY KEY)")
            con.execute("INSERT INTO live_phase_limits VALUES (1)")
        con.executemany("INSERT INTO entry_auth_audit VALUES (?)",
                        [(a,) for a in audit_actions])
        con.commit()
        con.close()

    def _active_grant(self):
        now = int(time.time() * 1000)
        return (1, f"{now}:{os.getpid()}", now + 3600_000, now)

    def test_grant_active_row_missing_ever_set_crit(self, env):
        self._setup_db(env, self._active_grant(),
                       audit_actions=["LIVE_PHASE_SET"])
        r = _find(_run_checks(env), "auth:live-phase")
        assert r is not None and r[1] == "CRIT" and "silme" in r[2]

    def test_grant_active_row_missing_never_set_warn(self, env):
        self._setup_db(env, self._active_grant(), audit_actions=[])
        r = _find(_run_checks(env), "auth:live-phase")
        assert r is not None and r[1] == "WARN" and "hiç" in r[2]

    def test_grant_active_row_present_no_check(self, env):
        self._setup_db(env, self._active_grant(), limits_row=True,
                       audit_actions=["LIVE_PHASE_SET"])
        assert _find(_run_checks(env), "auth:live-phase") is None

    def test_no_grant_no_check(self, env):
        self._setup_db(env, None, audit_actions=["LIVE_PHASE_SET"])
        assert _find(_run_checks(env), "auth:live-phase") is None


# ---- operatör tercih durumları (2026-12-11 talimatı: SMTP iptal + pause) ---

class TestOperatorPreferenceState:
    """Operatör TERCİHLERİ sistem arızası ile KARIŞTIRILMAZ (talimat
    maddeleri 2-3): SMTP kanalı bilerek iptal edildiyse NA; ENTRY
    bilerek duraklatıldıysa OK (güvenli duruş). Beklenmeyen yönler
    (işaretsiz kimliksiz kanal; baseline pause iken resume) görünür
    kalır — gerçek arıza GİZLENMEZ."""

    def _alert_env(self, env, text):
        (env["tmp"] / "alert.env").write_text(text)

    def test_alert_channel_cancelled_na(self, env):
        _make_db(env["tmp"] / "canary_live.db")
        self._alert_env(env, "ALERT_CHANNEL=CANCELLED\n")
        r = _find(_run_checks(env), "alert:kanal")
        assert r[1] == "NA" and "İPTAL" in r[2] and "operatör kararı" in r[2]

    def test_alert_channel_missing_creds_without_marker_unknown(self, env):
        _make_db(env["tmp"] / "canary_live.db")
        self._alert_env(env, "ALERT_SMTP_HOST=smtp.example\n")
        r = _find(_run_checks(env), "alert:kanal")
        # işaret YOK + kimlik YOK → eski davranış korunur (bekleyen kurulum)
        assert r[1] == "UNKNOWN" and "kimlik bekleniyor" in r[2]

    def test_alert_channel_active_ok(self, env):
        _make_db(env["tmp"] / "canary_live.db")
        self._alert_env(
            env, "ALERT_SMTP_HOST=h\nALERT_SMTP_PORT=587\n"
                 "ALERT_SMTP_USER=u\nALERT_SMTP_PASS=p\nALERT_TO=t\n")
        r = _find(_run_checks(env), "alert:kanal")
        assert r[1] == "OK" and "AKTİF" in r[2]

    def _paused_state(self, env, live_val, baseline_val):
        _make_db(env["tmp"] / "canary_live.db")
        con = sqlite3.connect(str(env["tmp"] / "canary_live.db"))
        con.execute("INSERT INTO live_state VALUES ('entry_paused', ?)",
                    (live_val,))
        con.commit()
        con.close()
        (env["tmp"] / "baseline.json").write_text(
            json.dumps({"entry_paused": baseline_val,
                        "halt_state": "CANARY_ACTIVE",
                        "dir_enabled_long": "1",
                        "dir_enabled_short": "1"}))
        return _find(_run_checks(env), "state:entry_paused")

    def test_deliberate_pause_not_a_fault(self, env):
        """Bilerek kapatılan ENTRY arıza DEĞİLDİR: baseline 0, canlı 1 →
        OK (güvenli duruş), WARN/CRIT YOK."""
        r = self._paused_state(env, "1", "0")
        assert r[1] == "OK" and "güvenli duruş" in r[2]

    def test_unexpected_resume_still_visible(self, env):
        """Baseline pause iken RESUME görünür kalır: WARN (arıza taklidi
        yapılmaz, sessizce geçiştirilmez)."""
        r = self._paused_state(env, "0", "1")
        assert r[1] == "WARN" and "resume" in r[2]


# ---- deploy_canary_release preflight / dry-run (P0-A prosedürü) -----------

class TestDeployPreflightAndDryRun:
    def _load_deploy(self, env):
        return _load_by_path("deploy_canary_release_test_p0",
                             os.path.join(_REPO_ROOT, "deploy",
                                          "deploy_canary_release.py"))

    def _second_commit(self, repo):
        (repo / "second.txt").write_text("2\n")
        subprocess.run(["git", "-C", str(repo), "add", "second.txt"],
                       capture_output=True, check=True)
        subprocess.run(["git", "-C", str(repo), "-c", "user.email=t@t",
                        "-c", "user.name=t", "commit", "-q", "-m", "2"],
                       capture_output=True, check=True)
        return subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "HEAD"],
            capture_output=True, text=True, check=True).stdout.strip()

    def test_preflight_rejects_non_hex(self, env):
        dr = self._load_deploy(env)
        with pytest.raises(SystemExit):
            dr.preflight("kısa")

    def test_preflight_rejects_dirty_tree(self, env):
        dr = self._load_deploy(env)
        (env["repo"] / "dirty.txt").write_text("x")
        subprocess.run(["git", "-C", str(env["repo"]), "add", "dirty.txt"],
                       capture_output=True, check=True)
        with pytest.raises(SystemExit):
            dr.preflight("b" * 40)

    def test_preflight_rejects_non_ff(self, env):
        """Hedef HEAD'in İLERİSİNDE değilse RED (force/merge YASAK)."""
        dr = self._load_deploy(env)
        # CI-hermetiklik (run 48746234421 RED): GitHub runner'da global
        # git kimliği yoktur; commit-tree subprocess KAPSAMINDA kimlik
        # verilir (global config'e DOKUNULMAZ — _make_git_repo deseni).
        other = subprocess.run(
            ["git", "-C", str(env["repo"]), "-c", "user.name=t",
             "-c", "user.email=t@t", "commit-tree",
             "HEAD^{tree}", "-m", "yeni"],
            capture_output=True, text=True, check=True).stdout.strip()
        with pytest.raises(SystemExit):
            dr.preflight(other)

    def test_preflight_accepts_head_and_ff(self, env):
        dr = self._load_deploy(env)
        head, already = dr.preflight(env["head"])
        assert head == env["head"] and already is True
        # ff durumu: ileri commit üret, sonra HEAD'i geri sar (temiz ağaç)
        target = self._second_commit(env["repo"])
        subprocess.run(
            ["git", "-C", str(env["repo"]), "reset", "-q", "--hard",
             env["head"]], capture_output=True, check=True)
        head2, already2 = dr.preflight(target)
        assert already2 is False and head2 == env["head"]

    def test_dry_run_grant_renewal_off_by_default(self, env, capsys):
        """v2 §4: grant yenileme varsayılan KAPALI — dry-run planında
        operatör-onayı notu var, grant servisi tetikleme YOK."""
        dr = self._load_deploy(env)
        target = self._second_commit(env["repo"])
        rc = dr.deploy(target, execute=False)
        out = capsys.readouterr().out
        assert rc == 0
        assert "GRANT YENİLENMEZ" in out and "v2 §4" in out
        assert "canary-grant-renew.service" not in out.replace(
            "GRANT YENİLENMEZ", "")
        rc = dr.deploy(target, execute=False, renew_grant=True)
        out = capsys.readouterr().out
        assert rc == 0 and "OPERATÖR ONAYLI --renew-grant" in out


# ---- AŞAMA 2 madde 5 (2026-12-11): heartbeat LAST_OK kalıcı çözümü -------
#
# KÖK NEDEN: eski LAST_OK yazım kuralı (yalnız HEALTHY/DEGRADED) monitorü
# "son SORUNSUZ koşu"ya bağlamıştı. CRITICAL dizisi (ör. commit-pin
# bayatlaması) LAST_OK'u bayatlatıyor → monitor:heartbeat CRIT → kök neden
# çözülse bile monitor kendini iyileştiremiyordu (deploy adım 6 RED).
# ÇÖZÜM A: LAST_OK HER tamamlanan koşuda yazılır (canlılık semantiği;
# çözülmemiş CRITICAL'ı monitor:unresolved WARN taşır).

class TestLastOkLivenessSemantics:
    CRIT_ROWS = [("service:test", "OK", ""),
                 ("git:commit", "CRIT", "beklenmeyen commit")]
    OK_ROWS = [("service:test", "OK", ""),
               ("git:commit", "OK", "abc123"),
               ("runner:release", "OK", "abc123")]

    def test_critical_run_writes_last_ok(self, env, monkeypatch):
        """P0-B/madde 5 çözüm A: CRITICAL koşu da LAST_OK yazar (canlılık).
        Eski davranışta bu koşu yazmıyordu → heartbeat kaskadı."""
        rc, _, _ = _main(env, monkeypatch, ["--json"], self.CRIT_ROWS)
        assert rc == 2
        assert (env["logdir"] / "last_success_ts").exists()

    def test_check_only_writes_last_ok(self, env, monkeypatch):
        """--check-only koşusu da tamamlanmış bir koşudur — LAST_OK yazar
        (deploy adım 6 bu koşuyla heartbeat'i tazeler; timer ilk turda
        iyileşir)."""
        rc, _, _ = _main(env, monkeypatch, ["--json", "--check-only"],
                         self.CRIT_ROWS)
        assert rc == 2
        assert (env["logdir"] / "last_success_ts").exists()

    def test_healthy_still_writes_last_ok(self, env, monkeypatch):
        rc, _, _ = _main(env, monkeypatch, ["--json"], self.OK_ROWS)
        assert rc == 0
        assert (env["logdir"] / "last_success_ts").exists()


# ---- AŞAMA 2 madde 5: deploy adım 6 kapısı (parse_blocking_crits) --------

class TestParseBlockingCrits:
    def _dr(self, env):
        return _load_by_path("deploy_canary_release_test_m5",
                             os.path.join(_REPO_ROOT, "deploy",
                                          "deploy_canary_release.py"))

    @staticmethod
    def _json_line(checks):
        rec = {"verdict": "CRITICAL" if any(
            c[1] == "CRIT" for c in checks) else "HEALTHY",
            "checks": [{"name": n, "status": s, "detail": d}
                       for (n, s, d) in checks]}
        return json.dumps(rec)

    def test_empty_crits(self, env):
        dr = self._dr(env)
        out = self._json_line([("service:test", "OK", ""),
                               ("monitor:heartbeat", "OK", "taze")])
        assert dr.parse_blocking_crits(out) == []

    def test_only_monitor_self_checks_filtered(self, env):
        """Yalnız monitör-öz denetimleri CRIT → boş liste (deploy penceresi
        artefaktı; LAST_OK bu koşuyla tazelendi)."""
        dr = self._dr(env)
        out = self._json_line(
            [("git:commit", "OK", "abc"),
             ("monitor:heartbeat", "CRIT", "bayat"),
             ("monitor:unresolved", "CRIT", "çözülmemiş")])
        assert dr.parse_blocking_crits(out) == []

    def test_release_crit_blocks(self, env):
        """Release kimliği CRIT → kapida RED (isimle döner)."""
        dr = self._dr(env)
        out = self._json_line(
            [("git:commit", "CRIT", "beklenmeyen"),
             ("monitor:heartbeat", "CRIT", "bayat")])
        assert dr.parse_blocking_crits(out) == ["git:commit"]

    def test_multiple_release_crits_sorted(self, env):
        dr = self._dr(env)
        out = self._json_line(
            [("auth:grant", "CRIT", "x"),
             ("runner:release", "CRIT", "y"),
             ("monitor:heartbeat", "CRIT", "bayat")])
        assert dr.parse_blocking_crits(out) == ["auth:grant",
                                                "runner:release"]

    def test_garbage_returns_none(self, env):
        """JSON okunamıyorsa None — fail-closed (bilinemez → engel)."""
        dr = self._dr(env)
        assert dr.parse_blocking_crits("çöp metin\nikinci satır") is None

    def test_empty_returns_none(self, env):
        dr = self._dr(env)
        assert dr.parse_blocking_crits("") is None
        assert dr.parse_blocking_crits(None) is None

    def test_json_with_trailing_noise(self, env):
        """JSON son satırdaysa önündeki insan-okur satırlar sorun değil."""
        dr = self._dr(env)
        out = ("[12:00:00] 6/7 monitor doğrulaması…\n"
               + self._json_line([("git:commit", "OK", "abc")]))
        assert dr.parse_blocking_crits(out) == []


# ---- AŞAMA 2 madde 10 (2026-12-11): release_manifest CLI (rollback) -------

class TestReleaseManifestCLI:
    """release_manifest.py --write: rollback runbook'unun manifest adımı.
    Deploy aracının ATOMİK yazımını AYNI işlevle kullanır; HEAD uyuşmazsa
    rc=2 (fail-closed — onaysız commit manifeste yazılsa da RED)."""

    def _rm(self, env):
        return _load_by_path("release_manifest_cli_test_m10",
                             os.path.join(_REPO_ROOT, "deploy",
                                          "release_manifest.py"))

    def test_write_ok_and_verify(self, env):
        rm = self._rm(env)
        mpath = str(env["tmp"] / "m10.json")
        rc = rm.main(["--write", "--commit", env["head"],
                      "--label", "rollback-test",
                      "--repo", str(env["repo"]), "--path", mpath])
        assert rc == 0
        got, reason = rm.expected_commit(mpath)
        assert got == env["head"] and reason is None

    def test_write_head_mismatch_fails_closed(self, env):
        """Yazılan commit HEAD ile uyuşmuyorsa rc=2 (bilgi + RED)."""
        rm = self._rm(env)
        mpath = str(env["tmp"] / "m10b.json")
        fake = "e" * 40
        rc = rm.main(["--write", "--commit", fake,
                      "--repo", str(env["repo"]), "--path", mpath])
        assert rc == 2
        # manifest yine ATOMİK yazıldı (runbook kontrolü okuyabilir)
        got, _ = rm.expected_commit(mpath)
        assert got == fake

    def test_write_requires_commit(self, env):
        rm = self._rm(env)
        rc = rm.main(["--write", "--repo", str(env["repo"]),
                      "--path", str(env["tmp"] / "m10c.json")])
        assert rc == 2

    def test_write_rejects_malformed_commit(self, env):
        rm = self._rm(env)
        rc = rm.main(["--write", "--commit", "kısa",
                      "--repo", str(env["repo"]),
                      "--path", str(env["tmp"] / "m10d.json")])
        assert rc == 2
        assert not (env["tmp"] / "m10d.json").exists()

    def test_read_only_verify(self, env):
        rm = self._rm(env)
        mpath = str(env["tmp"] / "m10e.json")
        rc = rm.main(["--write", "--commit", env["head"],
                      "--repo", str(env["repo"]), "--path", mpath])
        assert rc == 0
        rc = rm.main(["--repo", str(env["repo"]), "--path", mpath])
        assert rc == 0
        rc = rm.main(["--repo", str(env["repo"]),
                      "--path", str(env["tmp"] / "yok.json")])
        assert rc == 2
