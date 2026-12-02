"""Poll Telegram for the settings server's opt-in private restart command."""

import asyncio
import re
import time

import requests


CONST_TELEGRAM_POLL_TIMEOUT = 10
CONST_TELEGRAM_POLL_INTERVAL = 2
CONST_TELEGRAM_ERROR_INTERVAL = 10
CONST_TELEGRAM_COMMAND_MAX_AGE = 60
CONST_TELEGRAM_RESTART_INTERVAL = 5
CONST_TELEGRAM_OFFSET_MAX_IDLE = 24 * 60 * 60


def _read_policy(read_config):
    try:
        config = read_config()
    except (AttributeError, OSError, TypeError, ValueError):
        return None
    if not isinstance(config, dict):
        return None
    advanced = config.get('advanced')
    if not isinstance(advanced, dict) or advanced.get('telegram_restart_enabled') is not True:
        return None

    token = advanced.get('telegram_bot_token')
    chat_id = advanced.get('telegram_chat_id')
    if not isinstance(token, str) or not re.fullmatch(r'[0-9]+:[A-Za-z0-9_-]+', token.strip()):
        return None
    if type(chat_id) is int:
        chat_id = str(chat_id)
    if not isinstance(chat_id, str) or not re.fullmatch(r'[1-9][0-9]{0,15}', chat_id.strip()):
        return None
    return token.strip(), int(chat_id)


def _telegram_request(token, method, body, read_timeout):
    try:
        response = requests.post(
            f'https://api.telegram.org/bot{token}/{method}',
            json=body,
            timeout=(3, read_timeout),
            allow_redirects=False,
        )
        if response.status_code != 200:
            return None
        payload = response.json()
    except (requests.RequestException, ValueError):
        return None
    if isinstance(payload, dict) and payload.get('ok') is True:
        return payload.get('result')
    return None


def _is_restart_message(update, chat_id, enabled_at):
    message = update.get('message')
    if not isinstance(message, dict) or message.get('text') != '/restart':
        return False
    if any(key in message for key in ('forward_origin', 'sender_chat', 'via_bot')):
        return False

    chat = message.get('chat')
    sender = message.get('from')
    sent_at = message.get('date')
    now = time.time()
    return (
        isinstance(chat, dict)
        and chat.get('type') == 'private'
        and type(chat.get('id')) is int and chat['id'] == chat_id
        and isinstance(sender, dict) and sender.get('is_bot') is not True
        and type(sender.get('id')) is int and sender['id'] == chat_id
        and type(sent_at) is int and enabled_at < sent_at <= now
        and now - sent_at <= CONST_TELEGRAM_COMMAND_MAX_AGE
    )


def _ordered_updates(updates):
    return sorted(
        (update for update in updates if isinstance(update, dict)
         and type(update.get('update_id')) is int and update['update_id'] > 0),
        key=lambda update: update['update_id'],
    )


async def run_telegram_commands(read_config, restart):
    """Run until cancelled. Recheck current authorization before using each update."""
    active_policy = None
    enabled_at = 0
    offset = 0
    offset_updated_at = 0
    last_restart_at = float('-inf')

    while True:
        policy = _read_policy(read_config)
        if policy != active_policy:
            active_policy = policy
            enabled_at = int(time.time())
            offset = 0
        if policy is None:
            await asyncio.sleep(CONST_TELEGRAM_POLL_INTERVAL)
            continue

        if offset and time.monotonic() - offset_updated_at >= CONST_TELEGRAM_OFFSET_MAX_IDLE:
            # Telegram can restart its update ID sequence after a week of inactivity.
            offset = 0
        token, chat_id = policy
        params = {'offset': offset, 'limit': 20, 'timeout': CONST_TELEGRAM_POLL_TIMEOUT, 'allowed_updates': ['message']}
        updates = await asyncio.to_thread(
            _telegram_request, token, 'getUpdates', params, CONST_TELEGRAM_POLL_TIMEOUT + 5,
        )
        if _read_policy(read_config) != policy:
            active_policy = None
            await asyncio.sleep(CONST_TELEGRAM_POLL_INTERVAL)
            continue
        if not isinstance(updates, list):
            await asyncio.sleep(CONST_TELEGRAM_ERROR_INTERVAL)
            continue

        for update in _ordered_updates(updates):
            update_id = update['update_id']
            if update_id < offset:
                continue
            offset = update_id + 1
            offset_updated_at = time.monotonic()
            if not _is_restart_message(update, chat_id, enabled_at):
                continue
            if _read_policy(read_config) != policy:
                active_policy = None
                break
            if time.monotonic() - last_restart_at < CONST_TELEGRAM_RESTART_INTERVAL:
                continue

            last_restart_at = time.monotonic()
            try:
                reply = await restart()
            except Exception:
                reply = '重新啟動未完成，請到本機查看實例狀態。'
            if _read_policy(read_config) != policy:
                active_policy = None
                break
            if isinstance(reply, str) and reply.strip():
                await asyncio.to_thread(
                    _telegram_request, token, 'sendMessage', {'chat_id': chat_id, 'text': reply[:4096]}, 5,
                )

        await asyncio.sleep(CONST_TELEGRAM_POLL_INTERVAL)
