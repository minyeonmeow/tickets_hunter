#!/usr/bin/env python3
#encoding=utf-8
import asyncio
import base64
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import threading
import time
import webbrowser
from datetime import datetime

import tornado
import tornado.websocket
from tornado.web import Application
from tornado.web import StaticFileHandler

import requests
import util
import standard_time
from runtime_manager import WorkerManager, supports_warm_worker
from telegram_commands import run_telegram_commands
from tixcraft_urls import get_tixcraft_restart_activity_url

from typing import (
    Dict,
    Any,
    Union,
    Optional,
    Awaitable,
    Tuple,
    List,
    Callable,
    Iterable,
    Generator,
    Type,
    TypeVar,
    cast,
    overload,
)


# Get script directory for resource paths
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))

CONST_APP_VERSION = "TicketsHunter (2026.10.17)"

CONST_MAXBOT_ANSWER_ONLINE_FILE = "MAXBOT_ONLINE_ANSWER.txt"
CONST_MAXBOT_CONFIG_FILE = "settings.json"
CONST_MAXBOT_INT28_FILE = "MAXBOT_INT28_IDLE.txt"
CONST_MAXBOT_INT28_QUIT_FILE = "MAXBOT_INT28_QUIT.txt"
CONST_MAXBOT_LAST_URL_FILE = "MAXBOT_LAST_URL.txt"
CONST_MAXBOT_QUESTION_FILE = "MAXBOT_QUESTION.txt"

# Phase 3 multi-instance dashboard: bot processes touch this file every few
# seconds; an instance counts as alive when its mtime is within the threshold.
# The threshold is generous because Cloudflare handling can stall the main
# loop for >10s, and a tight value would misreport a busy instance as dead.
CONST_HEARTBEAT_FILE = "heartbeat.txt"
CONST_HEARTBEAT_ALIVE_SEC = 30
CONST_SETTINGS_STARTED_AT = time.time()

CONST_SERVER_PORT = 16888
GLOBAL_SERVER_SHUTDOWN = False

# Multi-instance profiles: each profile is a full settings.json copy
# stored under profiles/<name>.json; "default" maps to settings.json.
CONST_PROFILES_DIR = "profiles"
CONST_DEFAULT_PROFILE = "default"
CONST_PROFILE_NAME_RE = r'^[A-Za-z0-9_-]{1,32}$'

def is_valid_profile_name(profile_name):
    return bool(re.match(CONST_PROFILE_NAME_RE, profile_name))

def get_profile_filepath(profile_name):
    """Resolve a profile name to its config filepath.

    Empty string or "default" maps to the legacy settings.json so
    requests without a profile parameter keep the original behavior.
    """
    app_root = util.get_app_root()
    if not profile_name or profile_name == CONST_DEFAULT_PROFILE:
        return os.path.join(app_root, CONST_MAXBOT_CONFIG_FILE)
    return os.path.join(app_root, CONST_PROFILES_DIR, profile_name + ".json")

def get_instance_state_filepath(profile_name, filename):
    """Resolve a state file (pause flag, last URL...) for an instance.

    Mirrors util.get_instance_state_path() resolution in the bot process:
    default keeps legacy root paths, named instances use instances/<id>/.
    """
    app_root = util.get_app_root()
    if not profile_name or profile_name == CONST_DEFAULT_PROFILE:
        return os.path.join(app_root, filename)
    return os.path.join(app_root, "instances", profile_name, filename)

def list_profile_names():
    profiles_dir = os.path.join(util.get_app_root(), CONST_PROFILES_DIR)
    names = []
    if os.path.isdir(profiles_dir):
        for filename in sorted(os.listdir(profiles_dir)):
            stem, ext = os.path.splitext(filename)
            if ext == ".json" and is_valid_profile_name(stem):
                names.append(stem)
    return [CONST_DEFAULT_PROFILE] + names

CONST_FROM_TOP_TO_BOTTOM = "from top to bottom"
CONST_FROM_BOTTOM_TO_TOP = "from bottom to top"
CONST_CENTER = "center"
CONST_RANDOM = "random"
CONST_SELECT_ORDER_DEFAULT = CONST_RANDOM
CONST_EXCLUDE_DEFAULT = "\"輪椅\",\"身障\",\"身心\",\"障礙\",\"愛心\",\"Restricted View\",\"燈柱遮蔽\",\"視線不完整\""
CONST_CAPTCHA_SOUND_FILENAME_DEFAULT = "assets/sounds/ding-dong.wav"
CONST_HOMEPAGE_DEFAULT = "about:blank"

CONST_OCR_CAPTCH_IMAGE_SOURCE_NON_BROWSER = "NonBrowser"
CONST_OCR_CAPTCH_IMAGE_SOURCE_CANVAS = "canvas"

CONST_WEBDRIVER_TYPE_NODRIVER = "nodriver"

CONST_SUPPORTED_SITES = ["https://kktix.com"
    ,"https://tixcraft.com (拓元)"
    ,"https://ticketmaster.sg"
    #,"https://ticketmaster.com"
    ,"https://teamear.tixcraft.com/ (添翼)"
    ,"https://www.indievox.com/ (獨立音樂)"
    ,"https://www.famiticket.com.tw (全網)"
    ,"https://ticket.ibon.com.tw/"
    ,"https://kham.com.tw/ (寬宏)"
    ,"https://ticket.com.tw/ (年代)"
    ,"https://tickets.udnfunlife.com/ (udn售票網)"
    ,"https://ticketplus.com.tw/ (遠大)"
    ,"===[香港或南半球的系統]==="
    ,"http://www.urbtix.hk/ (城市)"
    ,"https://www.cityline.com/ (買飛)"
    ,"https://hotshow.hkticketing.com/ (快達票)"
    ,"https://ticketing.galaxymacau.com/ (澳門銀河)"
    ,"http://premier.ticketek.com.au"
    ]

URL_DONATE = 'https://max-everyday.com/about/#donate'
URL_HELP = 'https://max-everyday.com/2018/03/tixcraft-bot/'
URL_RELEASE = 'https://github.com/bouob/tickets_hunter/releases'
URL_CHROME_DRIVER = 'https://chromedriver.chromium.org/'
URL_FIREFOX_DRIVER = 'https://github.com/mozilla/geckodriver/releases'
URL_EDGE_DRIVER = 'https://developer.microsoft.com/zh-tw/microsoft-edge/tools/webdriver/'


def get_default_config():
    config_dict={}

    config_dict["homepage"] = CONST_HOMEPAGE_DEFAULT
    config_dict["browser"] = "chrome"
    config_dict["language"] = "English"
    config_dict["ticket_number"] = 2
    config_dict["refresh_datetime"] = ""

    config_dict["ocr_captcha"] = {}
    config_dict["ocr_captcha"]["enable"] = True
    config_dict["ocr_captcha"]["beta"] = True
    config_dict["ocr_captcha"]["force_submit"] = True
    config_dict["ocr_captcha"]["image_source"] = CONST_OCR_CAPTCH_IMAGE_SOURCE_CANVAS
    config_dict["ocr_captcha"]["use_universal"] = True
    config_dict["ocr_captcha"]["path"] = "assets/model/universal"
    config_dict["ocr_captcha"]["provider"] = "local"
    config_dict["ocr_captcha"]["baidu_api_key"] = ""
    config_dict["ocr_captcha"]["baidu_secret_key"] = ""
    config_dict["ocr_captcha"]["baidu_timeout"] = 5
    config_dict["ocr_captcha"]["baidu_retry_interval"] = 1
    config_dict["webdriver_type"] = CONST_WEBDRIVER_TYPE_NODRIVER

    config_dict["date_auto_select"] = {}
    config_dict["date_auto_select"]["enable"] = True
    config_dict["date_auto_select"]["date_keyword"] = ""
    config_dict["date_auto_select"]["mode"] = CONST_SELECT_ORDER_DEFAULT

    config_dict["area_auto_select"] = {}
    config_dict["area_auto_select"]["enable"] = True
    config_dict["area_auto_select"]["mode"] = CONST_SELECT_ORDER_DEFAULT
    config_dict["area_auto_select"]["area_keyword"] = ""
    config_dict["keyword_exclude"] = CONST_EXCLUDE_DEFAULT

    config_dict['kktix']={}
    config_dict["kktix"]["auto_press_next_step_button"] = True
    config_dict["kktix"]["auto_fill_ticket_number"] = True
    config_dict["kktix"]["max_dwell_time"] = 90

    config_dict['cityline']={}

    config_dict['tixcraft']={}
    config_dict["tixcraft"]["pass_date_is_sold_out"] = True
    config_dict["tixcraft"]["auto_reload_coming_soon_page"] = True
    config_dict["tixcraft"]["allow_less_tickets"] = False


    # Contact information
    config_dict['contact']={}
    config_dict["contact"]["real_name"] = ""
    config_dict["contact"]["phone"] = ""
    config_dict["contact"]["credit_card_prefix"] = ""

    # Accounts section (cookies, accounts, passwords)
    config_dict['accounts']={}
    config_dict["accounts"]["tixcraft_sid"] = ""
    config_dict["accounts"]["ibonqware"] = ""
    config_dict["accounts"]["funone_session_cookie"] = ""
    config_dict["accounts"]["fansigo_cookie"] = ""
    config_dict["accounts"]["fansigo_account"] = ""
    config_dict["accounts"]["fansigo_password"] = ""
    config_dict["accounts"]["facebook_account"] = ""
    config_dict["accounts"]["kktix_account"] = ""
    config_dict["accounts"]["fami_account"] = ""
    config_dict["accounts"]["cityline_account"] = ""
    config_dict["accounts"]["urbtix_account"] = ""
    config_dict["accounts"]["hkticketing_account"] = ""
    config_dict["accounts"]["kham_account"] = ""
    config_dict["accounts"]["ticket_account"] = ""
    config_dict["accounts"]["udn_account"] = ""
    config_dict["accounts"]["ticketplus_account"] = ""

    config_dict["accounts"]["facebook_password"] = ""
    config_dict["accounts"]["kktix_password"] = ""
    config_dict["accounts"]["fami_password"] = ""
    config_dict["accounts"]["urbtix_password"] = ""
    config_dict["accounts"]["cityline_password"] = ""
    config_dict["accounts"]["hkticketing_password"] = ""
    config_dict["accounts"]["kham_password"] = ""
    config_dict["accounts"]["ticket_password"] = ""
    config_dict["accounts"]["udn_password"] = ""
    config_dict["accounts"]["ticketplus_password"] = ""

    # Advanced settings (non-credential settings only)
    config_dict['advanced']={}

    config_dict['advanced']['play_sound']={}
    config_dict["advanced"]["play_sound"]["ticket"] = True
    config_dict["advanced"]["play_sound"]["order"] = True
    config_dict["advanced"]["play_sound"]["filename"] = CONST_CAPTCHA_SOUND_FILENAME_DEFAULT

    config_dict["advanced"]["disable_adjacent_seat"] = False
    config_dict["advanced"]["hide_some_image"] = False
    config_dict["advanced"]["block_facebook_network"] = False

    config_dict["advanced"]["headless"] = False
    config_dict["advanced"]["verbose"] = True
    config_dict["advanced"]["show_timestamp"] = True
    config_dict["advanced"]["auto_guess_options"] = False
    config_dict["advanced"]["user_guess_string"] = ""
    config_dict["advanced"]["discount_code"] = ""

    # Server port for settings web interface (Issue #156)
    config_dict["advanced"]["server_port"] = CONST_SERVER_PORT
    config_dict["advanced"]["standard_time_enabled"] = True
    config_dict["advanced"]["standard_time_servers"] = ['time.stdtime.gov.tw', 'clock.stdtime.gov.tw']
    config_dict["advanced"]["standard_time_timeout"] = 1
    config_dict["advanced"]["standard_time_sync_interval"] = 300
    config_dict["advanced"]["standard_time_max_age"] = 900
    config_dict["advanced"]["standard_time_retry_interval"] = 30
    config_dict["advanced"]["standard_time_https_fallback"] = True
    config_dict["advanced"]["browser_connection_mode"] = "attach"
    config_dict["advanced"]["browser_port"] = 19327
    config_dict["advanced"]["warm_ticketplus_worker"] = True
    config_dict["advanced"]["warm_tixcraft_worker"] = True
    config_dict["advanced"]["tixcraft_http_api"] = True
    config_dict["advanced"]["tixcraft_api_submit_experiment"] = False
    config_dict["advanced"]["tixcraft_http_captcha_retries"] = 15
    config_dict["advanced"]["tixcraft_http_forbidden_retry_interval"] = 5
    config_dict["advanced"]["tixcraft_http_forbidden_retry_interval_max"] = 10
    config_dict["advanced"]["tixcraft_http_image_retry_interval"] = 0.2
    config_dict["advanced"]["tixcraft_captcha_refresh_timeout"] = 5
    config_dict["advanced"]["tixcraft_captcha_refresh_attempts"] = 3
    config_dict["advanced"]["tixcraft_http_dispatch_timeout"] = 1
    config_dict["advanced"]["ticketplus_queue_url_poll_interval"] = 0.05
    config_dict["advanced"]["ticketplus_queue_timing"] = True
    config_dict["advanced"]["ticketplus_stock_api"] = True
    config_dict["advanced"]["ticketplus_stock_api_timeout"] = 5
    config_dict["advanced"]["ibon_stock_api_timeout"] = 3
    config_dict["advanced"]["ibon_submit_api_timeout"] = 10
    config_dict["advanced"]["ibon_submit_recovery_limit"] = 3
    config_dict["advanced"]["ticketplus_direct_flow"] = False
    config_dict["advanced"]["ticketplus_session_api"] = True
    config_dict["advanced"]["ticketplus_session_api_cache_seconds"] = 60
    # remote_url will be dynamically generated based on server_port
    config_dict["advanced"]["remote_url"] = ""

    config_dict["advanced"]["auto_reload_page_interval"] = 1
    config_dict["advanced"]["tixcraft_soft_block_delay"] = ""
    config_dict["advanced"]["reset_browser_interval"] = 0
    config_dict["advanced"]["proxy_server_port"] = ""
    config_dict["advanced"]["window_size"] = "600,1024"

    config_dict["advanced"]["idle_keyword"] = ""
    config_dict["advanced"]["resume_keyword"] = ""
    config_dict["advanced"]["idle_keyword_second"] = ""
    config_dict["advanced"]["resume_keyword_second"] = ""

    config_dict["advanced"]["discord_webhook_url"] = ""
    config_dict["advanced"]["discord_message"] = ""
    config_dict["advanced"]["telegram_bot_token"] = ""
    config_dict["advanced"]["telegram_chat_id"] = ""
    config_dict["advanced"]["telegram_message"] = ""
    config_dict["advanced"]["telegram_restart_enabled"] = False

    # Keyword priority fallback (Feature 003)
    config_dict["date_auto_fallback"] = False  # default: strict mode (avoid unwanted purchases)
    config_dict["area_auto_fallback"] = False  # default: strict mode (avoid unwanted purchases)

    return config_dict

def read_last_url_from_file(profile_name=""):
    last_url_filepath = get_instance_state_filepath(profile_name, CONST_MAXBOT_LAST_URL_FILE)
    text = ""
    if os.path.exists(last_url_filepath):
        try:
            with open(last_url_filepath, "r", encoding="utf-8") as text_file:
                text = text_file.readline().strip()
        except Exception as e:
            print(f"[ERROR] Failed to read last_url from {last_url_filepath}: {e}")
    return text

def list_instance_ids():
    """Every instance the dashboard should show: all profiles (incl. default)
    plus any instances/<id>/ dir present on disk (covers CLI --instance runs
    without a matching profile json)."""
    ids = list(list_profile_names())
    instances_dir = os.path.join(util.get_app_root(), "instances")
    if os.path.isdir(instances_dir):
        for item in sorted(os.listdir(instances_dir)):
            if os.path.isdir(os.path.join(instances_dir, item)) and item not in ids:
                ids.append(item)
    return ids

def get_instance_status(profile_name, manager=None):
    """Liveness/pause/last-url snapshot for one instance, mirroring the bot's
    own state-file resolution (default -> root, named -> instances/<id>/)."""
    heartbeat_filepath = get_instance_state_filepath(profile_name, CONST_HEARTBEAT_FILE)
    alive = False
    if os.path.exists(heartbeat_filepath):
        try:
            alive = (time.time() - os.path.getmtime(heartbeat_filepath)) < CONST_HEARTBEAT_ALIVE_SEC
        except Exception:
            alive = False
    paused = os.path.exists(get_instance_state_filepath(profile_name, CONST_MAXBOT_INT28_FILE))
    record = util.read_instance_status(get_instance_state_filepath(profile_name, util.CONST_INSTANCE_STATUS_FILE))
    stopped = os.path.exists(get_instance_state_filepath(profile_name, CONST_MAXBOT_INT28_QUIT_FILE))
    state = "paused" if paused else "running"
    if record.get("state") == "error":
        state, alive = "error", False
    elif stopped:
        state = "stopping" if alive else "stopped"
    elif not alive:
        state = record["state"] if record.get("state") in ("stopped", "waiting_manual", "checkout_detached") else "idle"
        if record.get("state") == "starting" and time.time() - record.get("updated_at", 0) < 20:
            state = "starting"
    elif record.get("state") == "stopped":
        state, alive = "stopped", False
    elif paused:
        state = "paused"
    elif record.get("state") == "starting":
        state = "starting"
    elif record.get("state") == "waiting_manual":
        state = "waiting_manual"
    elif record.get("state") == "paused":
        state = "starting"
    result = {
        "id": profile_name or CONST_DEFAULT_PROFILE,
        "alive": alive,
        "paused": paused,
        "state": state,
        "error": record.get("message", "") if state == "error" else "",
        "error_id": record.get("event_id", "") if state == "error" else "",
        "notify_error": state == "error" and record.get("updated_at", 0) >= CONST_SETTINGS_STARTED_AT,
        "detail": record.get("message", "") if state in ("running", "starting", "waiting_manual", "checkout_detached") else "",
        "last_url": read_last_url_from_file(profile_name),
    }
    worker = manager.get(profile_name) if manager else None
    if worker:
        result.update(worker.snapshot())
        if worker.busy and not alive and state in ('idle', 'stopped'):
            result.update(state='starting', detail='正在準備工作程序並連接 Chrome。')
        if not alive and not worker.busy and state in ('idle', 'stopped'):
            result['detail'] = '工作程序已待命，尚未開始搶票。' if worker.ready.is_set() else '正在背景準備工作程序，尚未連接 Chrome。'
    return result

def _remove_ticketplus_retry_settings(advanced):
    advanced.pop("ticketplus_enqueue_retry_experiment", None)
    advanced.pop("ticketplus_enqueue_retry_interval", None)


def migrate_config(config_dict):
    """Migrate old config structure to new structure."""
    if config_dict is None:
        return config_dict

    # Migrate ocr_model_path from advanced to ocr_captcha.path
    if "advanced" in config_dict and "ocr_model_path" in config_dict["advanced"]:
        if "ocr_captcha" not in config_dict:
            config_dict["ocr_captcha"] = {}
        if "path" not in config_dict["ocr_captcha"]:
            config_dict["ocr_captcha"]["path"] = config_dict["advanced"]["ocr_model_path"]
        del config_dict["advanced"]["ocr_model_path"]

    # Ensure ocr_captcha.path exists
    if "ocr_captcha" in config_dict and "path" not in config_dict["ocr_captcha"]:
        config_dict["ocr_captcha"]["path"] = "assets/model/universal"

    # Migrate server_port: ensure old config has this field (Issue #156)
    if "advanced" in config_dict:
        config_dict["advanced"].pop("funone_auto_next", None)
        config_dict["advanced"].pop("funone_entry_retry_interval", None)
        _remove_ticketplus_retry_settings(config_dict["advanced"])
        config_dict["advanced"].setdefault("browser_connection_mode", "attach")
        config_dict["advanced"].setdefault("browser_port", 19327)
        if "server_port" not in config_dict["advanced"]:
            config_dict["advanced"]["server_port"] = CONST_SERVER_PORT

    # Migrate discount_code from accounts to advanced
    if "accounts" in config_dict and "discount_code" in config_dict["accounts"]:
        if "advanced" not in config_dict:
            config_dict["advanced"] = {}
        # Only migrate if advanced.discount_code doesn't exist or is empty
        if "discount_code" not in config_dict["advanced"] or not config_dict["advanced"]["discount_code"]:
            config_dict["advanced"]["discount_code"] = config_dict["accounts"]["discount_code"]
        del config_dict["accounts"]["discount_code"]

    # Ensure advanced.discount_code exists
    if "advanced" in config_dict and "discount_code" not in config_dict["advanced"]:
        config_dict["advanced"]["discount_code"] = ""

    # Ensure all default fields exist (fills missing keys from new versions)
    default = get_default_config()
    for section in ["advanced", "kktix", "tixcraft", "date_auto_select", "area_auto_select", "ocr_captcha", "contact", "accounts", "cityline"]:
        if section in default:
            if section not in config_dict or not isinstance(config_dict[section], dict):
                config_dict[section] = dict(default[section])
            else:
                for key, value in default[section].items():
                    if key not in config_dict[section]:
                        config_dict[section][key] = value

    # Top-level scalar fields (auto-fill any missing non-section keys)
    dict_sections = {k for k, v in default.items() if isinstance(v, dict)}
    for key, value in default.items():
        if key not in dict_sections and key not in config_dict:
            config_dict[key] = value

    return config_dict

def load_json(profile_name=""):
    config_filepath = get_profile_filepath(profile_name)

    config_dict = None
    if os.path.isfile(config_filepath):
        try:
            config_dict = util.load_json_file(config_filepath)
        except Exception as e:
            print(f"[ERROR] Failed to load {config_filepath}: {e}")
            print("[ERROR] Settings file may be corrupted. Using default settings.")
            config_dict = get_default_config()
    else:
        config_dict = get_default_config()

    # Apply migrations for backward compatibility
    config_dict = migrate_config(config_dict)

    return config_filepath, config_dict

def reset_json():
    app_root = util.get_app_root()
    config_filepath = os.path.join(app_root, CONST_MAXBOT_CONFIG_FILE)
    if os.path.exists(str(config_filepath)):
        try:
            os.unlink(str(config_filepath))
        except Exception as exc:
            print(exc)
            pass

    config_dict = get_default_config()
    return config_filepath, config_dict

def maxbot_idle(profile_name=""):
    idle_filepath = get_instance_state_filepath(profile_name, CONST_MAXBOT_INT28_FILE)
    try:
        os.makedirs(os.path.dirname(idle_filepath), exist_ok=True)
        with open(idle_filepath, "w") as text_file:
            text_file.write("")
    except Exception as e:
        print(f"[ERROR] Failed to create idle file: {e}")

def maxbot_resume(profile_name=""):
    idle_filepath = get_instance_state_filepath(profile_name, CONST_MAXBOT_INT28_FILE)
    for i in range(3):
         util.force_remove_file(idle_filepath)

def maxbot_stop(profile_name=""):
    # Write a stop flag the bot main loop polls; on hit it runs the existing
    # clean shutdown (driver.stop + exit). Symmetric with maxbot_idle.
    stop_filepath = get_instance_state_filepath(profile_name, CONST_MAXBOT_INT28_QUIT_FILE)
    try:
        os.makedirs(os.path.dirname(stop_filepath), exist_ok=True)
        with open(stop_filepath, "w") as text_file:
            text_file.write("")
    except Exception as e:
        print(f"[ERROR] Failed to create stop file: {e}")

def launch_maxbot(profile_name="", instance_override=""):
    global launch_counter
    if "launch_counter" in globals():
        launch_counter += 1
    else:
        launch_counter = 0

    # Single point of flag cleanup: clear this instance's leftover stop/pause
    # flags so every RUN starts clean (a stale flag would otherwise instantly
    # stop or pause the freshly launched instance). instance_override (dup-RUN)
    # resolves to its own state dir, so clear that id when present.
    effective_instance = instance_override if instance_override else profile_name
    util.force_remove_file(get_instance_state_filepath(effective_instance, CONST_MAXBOT_INT28_QUIT_FILE))
    util.force_remove_file(get_instance_state_filepath(effective_instance, CONST_MAXBOT_INT28_FILE))
    util.force_remove_file(get_instance_state_filepath(effective_instance, util.CONST_BROWSER_DISCONNECT_FILE))
    util.write_instance_status("starting", "正在啟動搶票程序。", path=get_instance_state_filepath(effective_instance, util.CONST_INSTANCE_STATUS_FILE))

    config_filepath, config_dict = load_json(profile_name)

    script_name = "nodriver_tixcraft"

    # Non-default profiles launch with --input so the bot runs as that instance.
    input_filepath = ""
    if profile_name and profile_name != CONST_DEFAULT_PROFILE:
        input_filepath = config_filepath

    window_size = config_dict["advanced"]["window_size"]
    if len(window_size) > 0:
        if "," in window_size:
            size_array = window_size.split(",")
            # Older profiles may already carry an index segment; keep width,height only
            if len(size_array) > 2:
                size_array = size_array[:2]
                window_size = ",".join(size_array)
            target_width = int(size_array[0])
            target_left = target_width * launch_counter
            #print("target_left:", target_left)
            if target_left >= 1440:
                launch_counter = 0
            window_size = window_size + "," + str(launch_counter)
            #print("window_size:", window_size)

    # instance_override (dup-RUN) becomes --instance so a second instance of the
    # same profile gets its own state dir; main() prefers --instance over stem.
    threading.Thread(target=util.launch_maxbot, args=(script_name,input_filepath,"","","",window_size,), kwargs={"instance": instance_override}).start()

def change_maxbot_status_by_keyword():
    # Per-instance schedule: every profile (incl. default) pauses/resumes its
    # OWN instance using its own idle/resume keywords, so multi-open schedules
    # do not collide. maxbot_idle/resume(profile) resolve to that instance's
    # state dir. Ad-hoc / numbered instances (no profile json) are not scheduled
    # here -- their backing profile is only known to the launcher.
    for profile_name in list_profile_names():
        _, config_dict = load_json(profile_name)
        advanced = config_dict.get("advanced", {})
        if not any(advanced.get(key) for key in
                   ('idle_keyword', 'resume_keyword', 'idle_keyword_second', 'resume_keyword_second')):
            continue
        system_clock_data = standard_time.get_datetime(config_dict)
        if system_clock_data is None:
            standard_time.request_sync(config_dict)
            continue
        current_hms = system_clock_data.strftime('%H:%M:%S')
        current_sec = system_clock_data.strftime('%S')

        if len(advanced.get("idle_keyword", "")) > 0:
            if util.is_text_match_keyword(advanced["idle_keyword"], current_hms):
                maxbot_idle(profile_name)
        if len(advanced.get("resume_keyword", "")) > 0:
            if util.is_text_match_keyword(advanced["resume_keyword"], current_hms):
                maxbot_resume(profile_name)
        if len(advanced.get("idle_keyword_second", "")) > 0:
            if util.is_text_match_keyword(advanced["idle_keyword_second"], current_sec):
                maxbot_idle(profile_name)
        if len(advanced.get("resume_keyword_second", "")) > 0:
            if util.is_text_match_keyword(advanced["resume_keyword_second"], current_sec):
                maxbot_resume(profile_name)

def clean_tmp_file():
    app_root = util.get_app_root()
    remove_file_list = [CONST_MAXBOT_LAST_URL_FILE
        ,CONST_MAXBOT_INT28_FILE
        ,CONST_MAXBOT_INT28_QUIT_FILE
        ,CONST_MAXBOT_ANSWER_ONLINE_FILE
        ,CONST_MAXBOT_QUESTION_FILE
        ,CONST_HEARTBEAT_FILE
    ]
    for filename in remove_file_list:
         filepath = os.path.join(app_root, filename)
         util.force_remove_file(filepath)

    Root_Dir = util.get_app_root()
    target_folder = os.listdir(Root_Dir)
    for item in target_folder:
        if item.endswith(".tmp"):
            try:
                os.remove(os.path.join(Root_Dir, item))
            except Exception as e:
                print(f"[WARNING] Failed to remove {item}: {e}")

    # Remove orphan instance state dirs whose profile json no longer exists.
    # Note: instances launched with a custom --instance name (no matching
    # profile) lose their state dir on settings startup; CLI users should
    # name instances after their profile files.
    instances_dir = os.path.join(app_root, "instances")
    if os.path.isdir(instances_dir):
        valid_names = set(list_profile_names())
        for item in os.listdir(instances_dir):
            item_path = os.path.join(instances_dir, item)
            if os.path.isdir(item_path) and item not in valid_names:
                try:
                    shutil.rmtree(item_path)
                    print(f"[CLEANUP] Removed orphan instance dir: {item}")
                except Exception as e:
                    print(f"[WARNING] Failed to remove orphan instance dir {item}: {e}")

class NoCacheStaticFileHandler(StaticFileHandler):
    """Custom StaticFileHandler that prevents stale settings UI assets."""
    def set_extra_headers(self, path):
        # Keep settings UI assets uncached so help text and translations update immediately.
        if path in {'settings.html', 'help-content.js', 'settings.js'}:
            self.set_header('Cache-Control', 'no-cache, no-store, must-revalidate')
            self.set_header('Pragma', 'no-cache')
            self.set_header('Expires', '0')

class QuestionHandler(tornado.web.RequestHandler):
    def get(self):
        """Read the instance's MAXBOT_QUESTION.txt and return its content"""
        profile_name = self.get_query_argument("profile", "")
        if profile_name and not is_valid_profile_name(profile_name):
            self.set_status(400)
            self.write({"exists": False, "question": "", "error": "invalid profile name"})
            return
        question_text = ""
        question_file = get_instance_state_filepath(profile_name, CONST_MAXBOT_QUESTION_FILE)

        # Check if file exists
        if os.path.exists(question_file):
            try:
                with open(question_file, "r", encoding="utf-8") as f:
                    question_text = f.read().strip()
            except Exception as e:
                print(f"Error reading question file: {e}")

        # Return JSON response
        self.write({
            "exists": os.path.exists(question_file),
            "question": question_text
        })

class VersionHandler(tornado.web.RequestHandler):
    def get(self):
        self.write({"version":self.application.version})

def stop_all_bots():
    """Ask default, named and ad-hoc instances to stop without clearing their state."""
    names = {CONST_DEFAULT_PROFILE}
    directory = os.path.join(util.get_app_root(), "instances")
    if os.path.isdir(directory):
        names.update(name for name in os.listdir(directory)
                     if is_valid_profile_name(name) and os.path.isdir(os.path.join(directory, name)))
    for name in names:
        maxbot_stop(name)


def request_settings_shutdown(app=None):
    global GLOBAL_SERVER_SHUTDOWN
    stop_all_bots()
    GLOBAL_SERVER_SHUTDOWN = True
    if app:
        cancel_telegram_restart(app, CONST_DEFAULT_PROFILE)
    manager = getattr(app, 'workers', None) if app else globals().get('GLOBAL_WORKER_MANAGER')
    if manager:
        threading.Thread(target=manager.close, daemon=True).start()


class SettingsPageConnection(tornado.websocket.WebSocketHandler):
    """One connection per page; background tabs need no JavaScript heartbeat timer."""
    def open(self):
        app = self.application
        self.page_registered = True
        if app.ui_shutdown_handle:
            tornado.ioloop.IOLoop.current().remove_timeout(app.ui_shutdown_handle)
            app.ui_shutdown_handle = None
        app.ui_connections.add(self)

    def on_message(self, message):
        pass

    def on_close(self):
        if not getattr(self, "page_registered", False):
            return
        app = self.application
        app.ui_connections.discard(self)
        if not app.ui_connections and app.ui_shutdown_handle is None:
            app.ui_shutdown_handle = tornado.ioloop.IOLoop.current().call_later(
                5, self.shutdown_if_empty)

    def shutdown_if_empty(self):
        self.application.ui_shutdown_handle = None
        if not self.application.ui_connections:
            request_settings_shutdown(self.application)


class ShutdownHandler(tornado.web.RequestHandler):
    def get(self):
        request_settings_shutdown(self.application)
        self.write({"showdown": GLOBAL_SERVER_SHUTDOWN})

class StatusHandler(tornado.web.RequestHandler):
    def get(self):
        profile_name = self.get_query_argument("profile", "")
        if profile_name and not is_valid_profile_name(profile_name):
            self.set_status(400)
            self.write({"error": "invalid profile name"})
            return
        idle_filepath = get_instance_state_filepath(profile_name, CONST_MAXBOT_INT28_FILE)
        is_paused = os.path.exists(idle_filepath)
        url = read_last_url_from_file(profile_name)
        details = get_instance_status(profile_name, self.application.workers)
        self.write({**details, "status": details["state"] == "running", "last_url": url})

class InstancesHandler(tornado.web.RequestHandler):
    """Multi-instance overview: one row per instance with liveness, pause
    state and last URL. The dashboard polls this; per-instance pause/resume
    and 'pause all' reuse the existing /pause /resume endpoints per id."""
    def get(self):
        instances = [get_instance_status(name, self.application.workers) for name in list_instance_ids()]
        self.write({"instances": instances})

class ClockHandler(tornado.web.RequestHandler):
    def _clock_status(self, force=False):
        profile = self.get_query_argument('profile', '')
        if profile and not is_valid_profile_name(profile):
            self.set_status(400)
            self.write({'error': 'invalid profile name'})
            return
        _, config = load_json(profile)
        started = standard_time.request_sync(config, force=force)
        payload = dict(standard_time.get_status(config))
        payload.update(profile=profile or CONST_DEFAULT_PROFILE,
                       enabled=config.get('advanced', {}).get('standard_time_enabled', True) is not False,
                       sync_started=bool(started))
        self.set_header('Cache-Control', 'no-store')
        self.write(payload)

    def get(self):
        self._clock_status()


class ClockSyncHandler(ClockHandler):
    def post(self):
        # 校時在共用模組的背景執行緒進行，不讓 HTTP 請求等待 NTP。
        self._clock_status(force=True)


class AutoRefreshHandler(tornado.web.RequestHandler):
    def get(self):
        self.set_header("Cache-Control", "no-store")
        self.write({"enabled": util.is_auto_refresh_enabled()})

    def post(self):
        try:
            body = json.loads(self.request.body)
            if not isinstance(body, dict) or not isinstance(body.get("enabled"), bool):
                raise ValueError("enabled must be a boolean")
        except (ValueError, TypeError):
            self.set_status(400)
            self.write({"error": "enabled must be a boolean"})
            return
        try:
            util.set_auto_refresh_enabled(body["enabled"])
        except OSError:
            self.set_status(500)
            self.write({"error": "Unable to save auto-refresh mode"})
            return
        self.write({"enabled": util.is_auto_refresh_enabled()})


class PauseHandler(tornado.web.RequestHandler):
    def get(self):
        profile_name = self.get_query_argument("profile", "")
        if profile_name and not is_valid_profile_name(profile_name):
            self.set_status(400)
            self.write({"pause": False, "error": "invalid profile name"})
            return
        maxbot_idle(profile_name)
        self.write({"pause": True})

class ResumeHandler(tornado.web.RequestHandler):
    def get(self):
        profile_name = self.get_query_argument("profile", "")
        if profile_name and not is_valid_profile_name(profile_name):
            self.set_status(400)
            self.write({"resume": False, "error": "invalid profile name"})
            return
        maxbot_resume(profile_name)
        self.write({"resume": True})

class StopHandler(tornado.web.RequestHandler):
    async def get(self):
        profile_name = self.get_query_argument("profile", "")
        if profile_name and not is_valid_profile_name(profile_name):
            self.set_status(400)
            self.write({"stop": False, "error": "invalid profile name"})
            return
        maxbot_stop(profile_name)
        if not await disconnect_worker(self, profile_name):
            return
        self.write({"stop": True})

async def disconnect_worker(handler, profile):
    cancel_telegram_restart(handler.application, profile)
    worker = handler.application.workers.get(profile)
    if worker:
        try:
            await asyncio.to_thread(worker.request, 'disconnect')
        except (ValueError, OSError) as exc:
            handler.set_status(409)
            handler.write({"error": str(exc)})
            return False
    return True

class DisconnectHandler(tornado.web.RequestHandler):
    async def get(self):
        profile_name = self.get_query_argument("profile", "")
        if profile_name and not is_valid_profile_name(profile_name):
            self.set_status(400)
            self.write({"error": "invalid profile name"})
            return
        # A durable run boundary also reaches an offline or paused browser on its next attach.
        reset_path = get_instance_state_filepath(profile_name, util.CONST_BROWSER_SESSION_RESET_FILE)
        try:
            os.makedirs(os.path.dirname(reset_path), exist_ok=True)
            with open(reset_path, "w", encoding="ascii") as marker:
                marker.write(os.urandom(16).hex())
        except OSError:
            self.set_status(500)
            self.write({"error": "無法記錄斷開狀態，請稍後重試。"})
            return
        filepath = get_instance_state_filepath(profile_name, util.CONST_BROWSER_DISCONNECT_FILE)
        os.makedirs(os.path.dirname(filepath), exist_ok=True)
        with open(filepath, "w"):
            pass
        maxbot_stop(profile_name)
        if not await disconnect_worker(self, profile_name):
            return
        self.write({"disconnected": True})


class ForceStopHandler(tornado.web.RequestHandler):
    async def post(self):
        profile = self.get_query_argument("profile", "")
        if profile and not is_valid_profile_name(profile):
            self.set_status(400)
            self.write({"error": "invalid profile name"})
            return
        cancel_telegram_restart(self.application, profile)
        for filename in (util.CONST_BROWSER_DISCONNECT_FILE, CONST_MAXBOT_INT28_QUIT_FILE):
            path = get_instance_state_filepath(profile, filename)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w"):
                pass
        try:
            worker = self.application.workers.get(profile)
            if worker:
                await asyncio.to_thread(worker.close, True)
            pids = await asyncio.to_thread(util.stop_bot_processes, profile, True)
        except (ValueError, OSError, subprocess.TimeoutExpired):
            self.set_status(409)
            self.write({"error": "無法確認搶票程序已停止，請關閉原啟動視窗後重試。"})
            return
        util.force_remove_file(get_instance_state_filepath(profile, CONST_HEARTBEAT_FILE))
        util.force_remove_file(get_instance_state_filepath(profile, util.CONST_INSTANCE_STATUS_FILE))
        self.write({"stopped": True, "count": len(pids) + int(worker is not None)})


class RunHandler(tornado.web.RequestHandler):
    async def get(self):
        key = self.get_query_argument("instance", "") or self.get_query_argument("profile", "") or CONST_DEFAULT_PROFILE
        pending = getattr(self.application, 'launching_instances', set())
        self.application.launching_instances = pending
        if key in pending:
            self.set_status(409)
            self.write({"run": False, "error": "此實例正在連接，請稍候。"})
            return
        pending.add(key)
        try:
            await self.launch()
        finally:
            pending.discard(key)

    async def launch(self):
        profile_name = self.get_query_argument("profile", "")
        if profile_name and not is_valid_profile_name(profile_name):
            self.set_status(400)
            self.write({"run": False, "error": "invalid profile name"})
            return
        # Optional instance override: launch a second, numbered instance of the
        # same profile (dup-RUN). Validated with the same id rules.
        instance_override = self.get_query_argument("instance", "")
        if instance_override and not is_valid_profile_name(instance_override):
            self.set_status(400)
            self.write({"run": False, "error": "invalid instance name"})
            return
        display_name = instance_override or profile_name or CONST_DEFAULT_PROFILE
        _, config = load_json(profile_name)
        worker = self.application.workers.get(display_name)
        if worker and worker.snapshot()['worker_busy']:
            self.set_status(409)
            self.write({"run": False, "error": "此實例已有任務；暫停時請按繼續，重新開始前請先斷開。"})
            return
        advanced = config.get("advanced", {})
        attach = advanced.get("browser_connection_mode", "attach") == "attach"
        port = advanced.get("browser_port", 19327) if attach else None
        try:
            util.check_bot_start_locks(display_name, port)
            # Compatibility for legacy bots that own Chrome and predate locks.
            existing = [] if attach else await asyncio.to_thread(util.stop_bot_processes, display_name)
        except ValueError as exc:
            self.set_status(409)
            self.write({"run": False, "error": str(exc)})
            return
        except (OSError, subprocess.TimeoutExpired):
            self.set_status(409)
            self.write({"run": False, "error": "無法確認舊搶票程序狀態，請先強制停止此實例。"})
            return
        if existing or get_instance_status(display_name)["state"] == "starting":
            self.set_status(409)
            self.write({"run": False, "error": "此實例已有搶票程序。暫停時請按繼續；需重新連接請先斷開，無反應可用強制停止。"})
            return
        if attach:
            if not await asyncio.to_thread(util.is_browser_debug_port, port):
                self.set_status(409)
                self.write({"run": False, "error": f"無法連接 Chrome Port {port}。請先執行 start-browser.cmd，並確認腳本與介面使用相同 Port。"})
                return
        print('run button pressed. profile:', display_name)
        if supports_warm_worker(config):
            await self.start_worker(display_name, profile_name)
            return
        launch_maxbot(profile_name, instance_override)
        self.write({"run": True, "profile": display_name})

    async def start_worker(self, instance, profile):
        try:
            worker = self.application.workers.prepare(instance, get_profile_filepath(profile))
            await asyncio.to_thread(worker.request, 'start', config_path=get_profile_filepath(profile))
        except (ValueError, OSError) as exc:
            self.set_status(409)
            self.write({"run": False, "error": str(exc)})
            return
        self.write({"run": True, "profile": instance})

def cancel_telegram_restart(app, profile):
    cancelled = getattr(app, 'telegram_restart_cancel', None)
    if (profile or CONST_DEFAULT_PROFILE) == CONST_DEFAULT_PROFILE and cancelled:
        cancelled.set()


async def wait_for_telegram_restart(worker, run_id, status_path, previous_status_id, cancelled):
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        snapshot = worker.snapshot()
        if cancelled.is_set() or snapshot['run_id'] != run_id:
            return "已取消 Telegram 重新開始。"
        record = util.read_instance_status(status_path)
        if record.get('event_id') != previous_status_id:
            state = record.get('state')
            if state == 'running' and snapshot['worker_busy']:
                return "已返回拓元活動頁，已重新開始。"
            if state in ('error', 'waiting_manual', 'checkout_detached'):
                return record.get('message') or "請查看原購票分頁與設定頁狀態。"
        if not snapshot['worker_busy']:
            return "重新開始的任務已停止，請查看設定頁。"
        await asyncio.sleep(.25)
    return "已送出重新開始指令，請在設定頁查看連線與活動頁載入狀態。"


async def restart_default_tixcraft(app):
    instance = CONST_DEFAULT_PROFILE
    if instance in app.launching_instances:
        return "預設實例正在連接 Chrome，請稍候再試。"
    app.launching_instances.add(instance)
    cancelled = app.telegram_restart_cancel = asyncio.Event()
    try:
        config_path, config = load_json(instance)
        activity_url = get_tixcraft_restart_activity_url(config.get('homepage'))
        if not activity_url or not supports_warm_worker(config):
            return "請在預設實例設定拓元活動頁，並用原始碼版連接既有 Chrome、啟用拓元常駐模式。"
        advanced = config['advanced']
        if advanced.get('telegram_restart_enabled') is not True:
            return "Telegram 重新開始已關閉。"
        port = advanced.get('browser_port', 19327)
        if not await asyncio.to_thread(util.is_browser_debug_port, port):
            return "無法連接 Chrome。請先開啟購票用 Chrome，並確認連線 Port。"
        if cancelled.is_set() or load_json(instance)[1] != config:
            return "重新開始已取消，請確認設定後再傳送 /restart。"

        worker = app.workers.get(instance)
        if worker and worker.snapshot()['worker_busy']:
            # Preserve pending submissions and the browser's explicit disconnect generation.
            await asyncio.to_thread(worker.request, 'stop')
        util.check_bot_start_locks(instance, port)
        worker = await asyncio.to_thread(app.workers.prepare, instance)
        if cancelled.is_set() or load_json(instance)[1] != config:
            return "重新開始已取消，請確認設定後再傳送 /restart。"

        status_path = get_instance_state_filepath(instance, util.CONST_INSTANCE_STATUS_FILE)
        status_id = util.read_instance_status(status_path).get('event_id')
        reply = await asyncio.to_thread(worker.request, 'start', config_path=config_path,
                                        restart_activity_url=activity_url)
        return await wait_for_telegram_restart(worker, reply['run_id'], status_path, status_id, cancelled)
    except ValueError as exc:
        return str(exc)
    except OSError:
        return "無法完成斷開或重新開始，請查看設定頁的實例狀態。"
    finally:
        app.telegram_restart_cancel = None
        app.launching_instances.discard(instance)


class LoadJsonHandler(tornado.web.RequestHandler):
    def get(self):
        profile_name = self.get_query_argument("profile", "")
        if profile_name and not is_valid_profile_name(profile_name):
            self.set_status(400)
            self.write({"error": "invalid profile name"})
            return
        config_filepath, config_dict = load_json(profile_name)
        if self.application.warm_enabled and supports_warm_worker(config_dict):
            self.application.workers.prepare(profile_name, config_filepath)

        # Dynamically generate remote_url based on server_port (Issue #156)
        server_port = config_dict.get("advanced", {}).get("server_port", CONST_SERVER_PORT)
        if not isinstance(server_port, int) or server_port < 1024 or server_port > 65535:
            server_port = CONST_SERVER_PORT
        config_dict["advanced"]["remote_url"] = f'"http://127.0.0.1:{server_port}/"'

        self.write(config_dict)

class ResetJsonHandler(tornado.web.RequestHandler):
    def get(self):
        # Reset only applies to the default profile; named profiles are
        # managed via /profiles (delete and recreate instead).
        profile_name = self.get_query_argument("profile", "")
        if profile_name and profile_name != CONST_DEFAULT_PROFILE:
            self.set_status(400)
            self.write({"error": "reset only supports the default profile"})
            return
        config_filepath, config_dict = reset_json()
        util.save_json(config_dict, config_filepath)
        self.write(config_dict)

class SaveJsonHandler(tornado.web.RequestHandler):
    def post(self):
        _body = None
        is_pass_check = True
        error_message = ""
        error_code = 0

        if is_pass_check:
            is_pass_check = False
            try :
                _body = json.loads(self.request.body)
                is_pass_check = True
            except Exception:
                error_message = "wrong json format"
                error_code = 1002
                pass

        profile_name = self.get_query_argument("profile", "")
        if is_pass_check and profile_name and not is_valid_profile_name(profile_name):
            is_pass_check = False
            error_message = "invalid profile name"
            error_code = 1003

        if is_pass_check:
            advanced = _body.get("advanced", {})
            browser_port = advanced.get("browser_port", 19327)
            if (advanced.get("browser_connection_mode", "attach") not in ("attach", "launch")
                    or type(browser_port) is not int or not 1024 <= browser_port <= 65535):
                is_pass_check = False
                error_message = "Browser port must be an integer from 1024 to 65535."
                error_code = 1004

        if is_pass_check:
            config_filepath = get_profile_filepath(profile_name)
            os.makedirs(os.path.dirname(config_filepath), exist_ok=True)
            config_dict = _body
            _remove_ticketplus_retry_settings(config_dict["advanced"])

            if config_dict["kktix"]["max_dwell_time"] > 0:
                if config_dict["kktix"]["max_dwell_time"] < 15:
                    # min value is 15 seconds.
                    config_dict["kktix"]["max_dwell_time"] = 15

            if config_dict["advanced"]["reset_browser_interval"] > 0:
                if config_dict["advanced"]["reset_browser_interval"] < 20:
                    # min value is 20 seconds.
                    config_dict["advanced"]["reset_browser_interval"] = 20

            # due to cloudflare.
            if ".cityline.com" in config_dict["homepage"]:
                config_dict["webdriver_type"] = CONST_WEBDRIVER_TYPE_NODRIVER

            if util.save_json(config_dict, config_filepath) is False:
                self.set_status(500)
                self.write({"error": {"message": "設定儲存失敗，原設定已保留；請稍後重試。", "code": 1005}})
                return
            if self.application.warm_enabled and supports_warm_worker(config_dict):
                self.application.workers.prepare(profile_name, config_filepath)

        if not is_pass_check:
            self.set_status(401)
            self.write(dict(error=dict(message=error_message,code=error_code)))

        self.finish()

class ProfilesHandler(tornado.web.RequestHandler):
    """Manage instance profiles (full settings.json copies under profiles/)."""

    def get(self):
        # details carries each profile's homepage so the UI can show
        # platform tooltips and detect multiple KKTIX instances reliably.
        details = []
        for name in list_profile_names():
            homepage = ""
            try:
                with open(get_profile_filepath(name), encoding='utf-8') as json_data:
                    homepage = json.load(json_data).get("homepage", "")
            except Exception:
                pass
            details.append({"name": name, "homepage": homepage})
        self.write({"profiles": [d["name"] for d in details], "details": details})

    def post(self):
        """Create a new profile. Body: {"name": "...", "config": {...}}
        config is optional; falls back to current settings.json content."""
        try:
            _body = json.loads(self.request.body)
        except Exception:
            self.set_status(400)
            self.write({"success": False, "error": "wrong json format"})
            return

        profile_name = _body.get("name", "")
        if not is_valid_profile_name(profile_name) or profile_name == CONST_DEFAULT_PROFILE:
            self.set_status(400)
            self.write({"success": False, "error": "invalid profile name (allowed: A-Z a-z 0-9 _ -, max 32 chars)"})
            return

        config_filepath = get_profile_filepath(profile_name)
        if os.path.exists(config_filepath):
            self.set_status(409)
            self.write({"success": False, "error": "profile already exists"})
            return

        config_dict = _body.get("config")
        if not isinstance(config_dict, dict):
            _, config_dict = load_json()
        config_dict = migrate_config(config_dict)

        os.makedirs(os.path.dirname(config_filepath), exist_ok=True)
        util.save_json(config_dict, config_filepath)
        self.write({"success": True, "profile": profile_name})

    def delete(self):
        profile_name = self.get_query_argument("profile", "")
        if not is_valid_profile_name(profile_name) or profile_name == CONST_DEFAULT_PROFILE:
            self.set_status(400)
            self.write({"success": False, "error": "invalid profile name"})
            return
        config_filepath = get_profile_filepath(profile_name)
        if not os.path.exists(config_filepath):
            self.set_status(404)
            self.write({"success": False, "error": "profile not found"})
            return
        try:
            os.remove(config_filepath)
        except Exception as exc:
            self.set_status(500)
            self.write({"success": False, "error": str(exc)})
            return
        self.write({"success": True})

class SendkeyHandler(tornado.web.RequestHandler):
    def post(self):
        self.set_header("Access-Control-Allow-Origin", "*")
        self.set_header("Access-Control-Allow-Headers", "x-requested-with")
        self.set_header('Access-Control-Allow-Methods', 'POST, GET, OPTIONS')

        _body = None
        is_pass_check = True
        errorMessage = ""
        errorCode = 0

        if is_pass_check:
            is_pass_check = False
            try :
                _body = json.loads(self.request.body)
                is_pass_check = True
            except Exception:
                errorMessage = "wrong json format"
                errorCode = 1001
                pass

        if is_pass_check:
            app_root = util.get_app_root()
            if "token" in _body:
                tmp_file = _body["token"] + ".tmp"
                config_filepath = os.path.join(app_root, tmp_file)
                util.save_json(_body, config_filepath)

        self.write({"return": True})

class TestDiscordWebhookHandler(tornado.web.RequestHandler):
    ALLOWED_HOSTS = ("discord.com", "discordapp.com")

    def post(self):
        try:
            body = json.loads(self.request.body)
        except Exception:
            self.write({"success": False, "message": "wrong json format"})
            return

        webhook_url = body.get("webhook_url", "").strip()
        if not webhook_url:
            self.write({"success": False, "message": "webhook URL is empty"})
            return

        from urllib.parse import urlparse
        try:
            parsed = urlparse(webhook_url)
        except Exception:
            self.write({"success": False, "message": "invalid URL format"})
            return

        if parsed.scheme != "https":
            self.write({"success": False, "message": "only HTTPS URLs are allowed"})
            return

        if not any(parsed.netloc == host or parsed.netloc.endswith("." + host) for host in self.ALLOWED_HOSTS):
            self.write({"success": False, "message": "only Discord webhook URLs are allowed"})
            return

        if not parsed.path.startswith("/api/webhooks/"):
            self.write({"success": False, "message": "invalid Discord webhook URL format"})
            return

        _, config_dict = load_json()
        debug = util.create_debug_logger(config_dict)

        custom_message = body.get("custom_message", "").strip()
        content = custom_message if custom_message else "[Test] Tickets Hunter webhook test successful!"
        payload = {
            "content": content,
            "username": "Tickets Hunter"
        }
        try:
            response = requests.post(webhook_url, json=payload, timeout=5.0)
            if response.status_code in (200, 204):
                debug.log("[Discord Webhook] Test OK")
                self.write({"success": True, "message": "ok"})
            else:
                debug.log("[Discord Webhook] Test failed: HTTP %d" % response.status_code)
                self.write({"success": False, "message": "HTTP %d" % response.status_code})
        except Exception as exc:
            debug.log("[Discord Webhook] Test failed: %s" % str(exc))
            self.write({"success": False, "message": str(exc)})

class TelegramChatsHandler(tornado.web.RequestHandler):
    async def post(self):
        try:
            token = json.loads(self.request.body).get("bot_token", "").strip()
        except (ValueError, AttributeError):
            token = ""
        if not re.fullmatch(r"\d+:[A-Za-z0-9_-]+", token):
            self.write({"error": "invalid_token"})
            return

        try:
            response = await asyncio.to_thread(
                requests.get, f"https://api.telegram.org/bot{token}/getUpdates",
                timeout=5, allow_redirects=False,
            )
            result = response.json()
        except (requests.RequestException, ValueError):
            self.write({"error": "unavailable"})
            return
        if response.status_code == 409:
            self.write({"error": "conflict"})
            return
        if response.status_code in (401, 404):
            self.write({"error": "invalid_token"})
            return
        updates = result.get("result") if isinstance(result, dict) and result.get("ok") is True else None
        if not isinstance(updates, list):
            self.write({"error": "unavailable"})
            return

        chats = {}
        for update in reversed(updates):
            if not isinstance(update, dict):
                continue
            message = update.get("message") or update.get("channel_post")
            chat = message.get("chat") if isinstance(message, dict) else None
            if isinstance(chat, dict) and type(chat.get("id")) is int:
                chat_type = chat.get("type")
                if chat_type in ("private", "group", "supergroup", "channel"):
                    chats.setdefault(chat["id"], {"id": str(chat["id"]), "type": chat_type})
        self.write({"chats": list(chats.values())})


class TestTelegramHandler(tornado.web.RequestHandler):
    def post(self):
        try:
            body = json.loads(self.request.body)
        except Exception:
            self.write({"success": False, "message": "wrong json format"})
            return

        bot_token = body.get("bot_token", "").strip()
        chat_id = body.get("chat_id", "").strip()

        if not bot_token:
            self.write({"success": False, "message": "Bot Token is empty"})
            return

        import re
        if not re.match(r'^\d+:[A-Za-z0-9_-]+$', bot_token):
            self.write({"success": False, "message": "Bot Token format invalid"})
            return

        if not chat_id:
            self.write({"success": False, "message": "Chat ID is empty"})
            return

        chat_ids = [cid.strip() for cid in chat_id.split(",") if cid.strip()]
        if not chat_ids:
            self.write({"success": False, "message": "Chat ID is empty"})
            return

        invalid_ids = [cid for cid in chat_ids if not re.match(r'^-?\d+$', cid)]
        if invalid_ids:
            self.write({"success": False, "message": "Chat ID format invalid: %s" % ", ".join(invalid_ids)})
            return

        _, config_dict = load_json()
        debug = util.create_debug_logger(config_dict)

        url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
        custom_message = body.get("custom_message", "").strip()
        text = custom_message if custom_message else "[Test] Tickets Hunter Telegram test successful!"
        errors = []
        ok_count = 0
        for cid in chat_ids:
            try:
                payload = {"chat_id": cid, "text": text}
                response = requests.post(url, json=payload, timeout=5.0)
                result = response.json()
                if response.status_code == 200 and result.get("ok", False):
                    ok_count += 1
                else:
                    desc = result.get("description", "HTTP %d" % response.status_code)
                    errors.append(f"{cid}: {desc}")
            except (requests.RequestException, ValueError) as exc:
                safe_msg = str(exc).replace(bot_token, "***") if bot_token else str(exc)
                errors.append(f"{cid}: {safe_msg}")

        if ok_count == len(chat_ids):
            debug.log("[Telegram] Test OK (%d chat(s))" % ok_count)
            self.write({"success": True, "message": "ok"})
        elif ok_count > 0:
            debug.log("[Telegram] Test partial: %d/%d OK" % (ok_count, len(chat_ids)))
            self.write({"success": True, "message": "%d/%d OK, errors: %s" % (ok_count, len(chat_ids), "; ".join(errors))})
        else:
            msg = "; ".join(errors)
            debug.log("[Telegram] Test failed: %s" % msg)
            self.write({"success": False, "message": msg})

class OcrHandler(tornado.web.RequestHandler):
    def get(self):
        self.write({"answer": "1234"})

    def post(self):
        self.set_header("Access-Control-Allow-Origin", "*")
        self.set_header("Access-Control-Allow-Headers", "x-requested-with")
        self.set_header('Access-Control-Allow-Methods', 'POST, GET, OPTIONS')

        _body = None
        is_pass_check = True
        errorMessage = ""
        errorCode = 0

        if is_pass_check:
            is_pass_check = False
            try :
                _body = json.loads(self.request.body)
                is_pass_check = True
            except Exception:
                errorMessage = "wrong json format"
                errorCode = 1001
                pass

        img_base64 = None
        image_data = ""
        if is_pass_check:
            if 'image_data' in _body:
                image_data = _body['image_data']
                if len(image_data) > 0:
                    img_base64 = base64.b64decode(image_data)
            else:
                errorMessage = "image_data not exist"
                errorCode = 1002

        #print("is_pass_check:", is_pass_check)
        #print("errorMessage:", errorMessage)
        #print("errorCode:", errorCode)
        ocr_answer = ""
        if not img_base64 is None:
            try:
                ocr_answer = self.application.ocr.classification(img_base64)
                print("ocr_answer:", ocr_answer)
            except Exception as exc:
                pass

        self.write({"answer": ocr_answer})

class QueryHandler(tornado.web.RequestHandler):
    def format_config_keyword_for_json(self, user_input):
        if len(user_input) > 0:
            # Remove any existing quotes first
            user_input = user_input.replace('"', '').replace("'", '')

            # Add quotes to each keyword
            # Use semicolon as the ONLY delimiter (Issue #23)
            if util.CONST_KEYWORD_DELIMITER in user_input:
                items = user_input.split(util.CONST_KEYWORD_DELIMITER)
                user_input = ','.join([f'"{item.strip()}"' for item in items if item.strip()])
            else:
                user_input = f'"{user_input.strip()}"'
        return user_input

    def compose_as_json(self, user_input):
        user_input = self.format_config_keyword_for_json(user_input)
        return "{\"data\":[%s]}" % user_input

    def get(self):
        global txt_answer_value
        answer_text = ""
        try:
            answer_text = txt_answer_value.get().strip()
        except Exception as exc:
            pass
        answer_text_output = self.compose_as_json(answer_text)
        #print("answer_text_output:", answer_text_output)
        self.write(answer_text_output)

def create_application(ocr=None):
    app = Application([
        ("/settings-page", SettingsPageConnection),
        ("/version", VersionHandler),
        ("/shutdown", ShutdownHandler),
        ("/sendkey", SendkeyHandler),

        # status api
        ("/status", StatusHandler),
        ("/instances", InstancesHandler),
        ("/clock", ClockHandler),
        ("/clock/sync", ClockSyncHandler),
        ("/auto_refresh", AutoRefreshHandler),
        ("/pause", PauseHandler),
        ("/resume", ResumeHandler),
        ("/stop", StopHandler),
        ("/disconnect", DisconnectHandler),
        ("/force_stop", ForceStopHandler),
        ("/run", RunHandler),
        
        # json api
        ("/load", LoadJsonHandler),
        ("/save", SaveJsonHandler),
        ("/reset", ResetJsonHandler),
        ("/profiles", ProfilesHandler),

        ("/test_discord_webhook", TestDiscordWebhookHandler),
        ("/test_telegram", TestTelegramHandler),
        ("/telegram_chats", TelegramChatsHandler),
        ("/ocr", OcrHandler),
        ("/query", QueryHandler),
        ("/question", QuestionHandler),
        ('/(.*)', NoCacheStaticFileHandler, {"path": os.path.join(SCRIPT_DIR, 'www')}),
    ])
    app.ocr = ocr;
    app.version = CONST_APP_VERSION;
    app.ui_connections = set()
    app.ui_shutdown_handle = None
    app.workers = WorkerManager(util.get_app_root())
    app.launching_instances = set()
    app.telegram_restart_cancel = None
    app.warm_enabled = False

    return app


async def main_server():
    ocr = None
    try:
        import ddddocr
        ocr = ddddocr.DdddOcr(show_ad=False, beta=True)
    except Exception as exc:
        print(exc)
        pass

    app = create_application(ocr)
    global GLOBAL_WORKER_MANAGER
    app.warm_enabled = True

    # Get server_port from config, fallback to default (Issue #156)
    config_filepath, config_dict = load_json()
    server_port = config_dict.get("advanced", {}).get("server_port", CONST_SERVER_PORT)

    # Validate port range
    if not isinstance(server_port, int) or server_port < 1024 or server_port > 65535:
        print(f"[WARNING] Invalid server_port: {server_port}, using default: {CONST_SERVER_PORT}")
        server_port = CONST_SERVER_PORT

    app.listen(server_port)
    GLOBAL_WORKER_MANAGER = app.workers
    stop_all_bots()
    threading.Thread(target=settgins_gui_timer, daemon=True).start()
    print("server running on port:", server_port)

    open_settings_page(server_port)
    if supports_warm_worker(config_dict):
        app.workers.prepare(CONST_DEFAULT_PROFILE, config_filepath)
    telegram_task = asyncio.create_task(run_telegram_commands(
        lambda: util.load_json_file(config_filepath), lambda: restart_default_tixcraft(app)))
    try:
        await asyncio.Event().wait()
    finally:
        telegram_task.cancel()
        await asyncio.gather(telegram_task, return_exceptions=True)
        await asyncio.to_thread(app.workers.close)


def open_settings_page(server_port):
    """Open the UI for both a new server and an already running server."""
    url = f"http://127.0.0.1:{server_port}/settings.html"
    print("goto url:", url)
    if os.environ.get("TICKETS_HUNTER_NO_BROWSER") == "1":
        return
    try:
        if webbrowser.open_new(url):
            return
    except Exception:
        pass
    if sys.platform == "win32":
        try:
            os.startfile(url)
            return
        except OSError:
            pass
    print("無法自動開啟設定頁，請在瀏覽器開啟：", url)


def get_server_port():
    """Get server port from config file, fallback to default."""
    _, config_dict = load_json()
    server_port = config_dict.get("advanced", {}).get("server_port", CONST_SERVER_PORT)
    if not isinstance(server_port, int) or server_port < 1024 or server_port > 65535:
        server_port = CONST_SERVER_PORT
    return server_port

def reuse_settings_server(server_port):
    """Reuse the listener only if it responds as the local settings service."""
    if not util.is_connectable(server_port, "127.0.0.1"):
        return False

    version = None
    try:
        with requests.Session() as session:
            session.trust_env = False
            response = session.get(f"http://127.0.0.1:{server_port}/version", timeout=(0.5, 1),
                                   allow_redirects=False)
            if response.status_code == 200:
                payload = response.json()
                if isinstance(payload, dict):
                    version = payload.get("version")
    except (requests.RequestException, ValueError):
        pass

    if not isinstance(version, str) or not version.startswith("TicketsHunter ("):
        raise RuntimeError(f"設定網頁 Port {server_port} 已被占用，但 Tickets Hunter 設定服務未正常回應。"
                           "請關閉原設定程式，或改用其他設定網頁 Port 後再啟動。")
    open_settings_page(server_port)
    return True


def web_server():
    server_port = get_server_port()
    if not reuse_settings_server(server_port):
        asyncio.run(main_server())


def settgins_gui_timer():
    while True:
        change_maxbot_status_by_keyword()
        time.sleep(0.4)
        if GLOBAL_SERVER_SHUTDOWN:
            break

def apply_startup_ports():
    """Persist validated choices from the local launcher before opening the UI."""
    overrides = {}
    for key, variable in (("browser_port", "TICKETS_HUNTER_START_BROWSER_PORT"),
                          ("server_port", "TICKETS_HUNTER_START_SERVER_PORT")):
        value = os.environ.get(variable)
        if value is None:
            continue
        try:
            port = int(value)
        except ValueError:
            raise ValueError("啟動 Port 必須是 1024 到 65535 的整數。") from None
        if not 1024 <= port <= 65535:
            raise ValueError("啟動 Port 必須是 1024 到 65535 的整數。")
        overrides[key] = port
    if not overrides:
        return
    config_filepath = get_profile_filepath("")
    if os.path.isfile(config_filepath):
        with open(config_filepath, encoding="utf-8") as config_file:
            config = json.load(config_file)
    else:
        config = get_default_config()
    advanced = config.setdefault("advanced", {})
    advanced.update(overrides)
    if advanced.get("browser_port", 19327) == advanced.get("server_port", CONST_SERVER_PORT):
        raise ValueError("Chrome 連接 Port 與設定網頁 Port 不可相同。")
    util.save_json(config, config_filepath)


if __name__ == "__main__":
    apply_startup_ports()
    try:
        if reuse_settings_server(get_server_port()):
            sys.exit(0)
    except RuntimeError as exc:
        sys.exit(str(exc))

    server_errors = []

    def run_web_server():
        try:
            web_server()
        except Exception as exc:
            server_errors.append(exc)

    server_thread = threading.Thread(target=run_web_server, daemon=True)
    server_thread.start()

    print("To exit web server press Ctrl + C.")
    try:
        while not GLOBAL_SERVER_SHUTDOWN and server_thread.is_alive():
            time.sleep(0.4)
    except KeyboardInterrupt:
        pass
    finally:
        GLOBAL_SERVER_SHUTDOWN = True
        manager = globals().get('GLOBAL_WORKER_MANAGER')
        if manager:
            stop_all_bots()
            manager.close()
    if server_errors:
        sys.exit(str(server_errors[0]))
    print("Bye bye, see you next time.")
