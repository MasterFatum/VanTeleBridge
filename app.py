from flask import Flask, render_template, request
from flask_socketio import SocketIO, emit, join_room, leave_room
import redis
import json
import threading

app = Flask(__name__)
app.config['SECRET_KEY'] = 'secret!'
socketio = SocketIO(app, cors_allowed_origins='*', async_mode='threading')

# Redis для хранения очереди и кросс-воркер коммуникации
redis_client = None
use_redis = False
pubsub = None

try:
    redis_client = redis.Redis(host='localhost', port=6379, db=0, decode_responses=True)
    redis_client.ping()
    pubsub = redis_client.pubsub()
    pubsub.subscribe('tuctuc:match')
    use_redis = True
    print("Redis подключён")
except Exception:
    print("Redis недоступен, используем локальную очередь")
    redis_client = None

# Redis ключи
USER_MAP_KEY = 'tuctuc:users'
QUEUE_KEY = 'tuctuc:queue'
MATCH_CHANNEL = 'tuctuc:match'

# Локальная очередь (fallback)
waiting_queue = []
user_map = {}


def on_message(msg):
    """Обработчик сообщений Redis pub/sub"""
    if msg['type'] == 'message':
        find_match()


def notify_find_match():
    """Уведомить все воркеры что нужно проверить пару"""
    if use_redis:
        redis_client.publish(MATCH_CHANNEL, 'find')


# Запускаем слушатель Redis в фоновом потоке
if use_redis:
    threading.Thread(target=lambda: [on_message(m) for m in pubsub.listen()], daemon=True).start()


@socketio.on('connect')
def handle_connect():
    pass


@socketio.on('join_room')
def handle_join_room(data):
    room = data.get('room')
    if room:
        join_room(room)


@socketio.on('leave_room')
def handle_leave_room(data):
    room = data.get('room')
    if room:
        leave_room(room)


@socketio.on('find_partner')
def handle_find_partner(data):
    country_pref = data.get('country', 'any')
    gender_pref = data.get('gender', 'any')
    sid = request.sid

    if use_redis:
        # Сохраняем предпочтения пользователя
        redis_client.hset(USER_MAP_KEY, sid, json.dumps({
            'country_pref': country_pref,
            'gender_pref': gender_pref
        }))

        # Добавляем в очередь
        redis_client.lpush(QUEUE_KEY, sid)
    else:
        # Локальная очередь
        global waiting_queue
        waiting_queue = [u for u in waiting_queue if u['sid'] != sid]
        waiting_queue.append({
            'sid': sid,
            'country_pref': country_pref,
            'gender_pref': gender_pref
        })
        user_map[sid] = {
            'country_pref': country_pref,
            'gender_pref': gender_pref
        }

    # Уведомляем пользователя
    emit('status', 'Поиск собеседника...')

    # Проверяем пару и уведомляем другие воркеры
    find_match()
    notify_find_match()


def are_compatible(user1, user2):
    country_match = user1['country_pref'] == 'any' or user2['country_pref'] == 'any' or user1['country_pref'] == user2['country_pref']
    gender_match = user1['gender_pref'] == 'any' or user2['gender_pref'] == 'any' or user1['gender_pref'] == user2['gender_pref']
    return country_match and gender_match


def find_match():
    """Найти пару из Redis очереди или локальной"""
    if use_redis:
        queue = redis_client.lrange(QUEUE_KEY, 0, -1)
        if len(queue) < 2:
            return

        sid1 = queue[-1]
        sid2 = queue[-2]

        user1_raw = redis_client.hget(USER_MAP_KEY, sid1)
        user2_raw = redis_client.hget(USER_MAP_KEY, sid2)

        if not user1_raw or not user2_raw:
            return

        user1_data = json.loads(user1_raw)
        user2_data = json.loads(user2_raw)

        if not are_compatible(user1_data, user2_data):
            return

        redis_client.lrem(QUEUE_KEY, 1, sid1)
        redis_client.lrem(QUEUE_KEY, 1, sid2)
        redis_client.hdel(USER_MAP_KEY, sid1, sid2)
    else:
        global waiting_queue
        if len(waiting_queue) < 2:
            return

        for i in range(len(waiting_queue)):
            for j in range(i + 1, len(waiting_queue)):
                u1 = waiting_queue[i]
                u2 = waiting_queue[j]
                if are_compatible(u1, u2):
                    del waiting_queue[j]
                    del waiting_queue[i]
                    user_map.pop(u1['sid'], None)
                    user_map.pop(u2['sid'], None)
                    sid1 = u1['sid']
                    sid2 = u2['sid']
                    socketio.emit('connect_with', {
                        'client1': sid1,
                        'client2': sid2
                    }, room=sid1)
                    socketio.emit('connect_with', {
                        'client1': sid1,
                        'client2': sid2
                    }, room=sid2)
                    return
        return

    socketio.emit('connect_with', {
        'client1': sid1,
        'client2': sid2
    }, room=sid1)
    socketio.emit('connect_with', {
        'client1': sid1,
        'client2': sid2
    }, room=sid2)


@socketio.on('signal')
def handle_signal(data):
    target = data.get('target')
    payload = data.get('payload')
    if target:
        socketio.emit('signal', {'payload': payload}, room=target, include_self=False)


@socketio.on('disconnect')
def handle_disconnect():
    print(f"Client disconnected: {request.sid}")
    if use_redis:
        redis_client.lrem(QUEUE_KEY, 1, request.sid)
        redis_client.hdel(USER_MAP_KEY, request.sid)
    else:
        global waiting_queue
        waiting_queue = [u for u in waiting_queue if u['sid'] != request.sid]
        user_map.pop(request.sid, None)
    socketio.emit('partner_disconnected')


@socketio.on('hangup')
def handle_hangup():
    print(f"Hangup от {request.sid}")
    socketio.emit('partner_disconnected')
    if use_redis:
        redis_client.lrem(QUEUE_KEY, 1, request.sid)
        redis_client.hdel(USER_MAP_KEY, request.sid)
    else:
        global waiting_queue
        waiting_queue = [u for u in waiting_queue if u['sid'] != request.sid]
        user_map.pop(request.sid, None)


@socketio.on('chat_message')
def handle_chat_message(data):
    target = data.get('target')
    text = data.get('text')
    if target and text:
        socketio.emit('chat_message', {'text': text}, room=target, include_self=False)


@app.route('/')
def chat():
    return render_template('chat.html', active_page='home')


@app.route('/rules')
def rules():
    return render_template('rules.html', active_page='rules')


@app.route('/contacts')
def contacts():
    return render_template('contacts.html', active_page='contacts')


@app.route('/privacy')
def privacy():
    return render_template('privacy.html', active_page='privacy')


if __name__ == '__main__':
    socketio.run(app, host='0.0.0.0', port=5000, debug=False)
