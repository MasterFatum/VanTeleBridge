from flask import Flask, render_template, request
from flask_socketio import SocketIO, emit, join_room, leave_room
import redis
import json

app = Flask(__name__)
app.config['SECRET_KEY'] = 'secret!'
socketio = SocketIO(app, cors_allowed_origins='*', async_mode='threading')

# Redis для хранения очереди
redis_client = redis.Redis(host='localhost', port=6379, db=0, decode_responses=True)

# Redis ключи
USER_MAP_KEY = 'tuctuc:users'
QUEUE_KEY = 'tuctuc:queue'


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

    # Сохраняем предпочтения пользователя
    redis_client.hset(USER_MAP_KEY, sid, json.dumps({
        'country_pref': country_pref,
        'gender_pref': gender_pref
    }))

    # Добавляем в очередь
    redis_client.lpush(QUEUE_KEY, sid)

    # Уведомляем пользователя
    emit('status', 'Поиск собеседника...')

    # Проверяем пару
    find_match()


def are_compatible(user1, user2):
    country_match = user1['country_pref'] == 'any' or user2['country_pref'] == 'any' or user1['country_pref'] == user2['country_pref']
    gender_match = user1['gender_pref'] == 'any' or user2['gender_pref'] == 'any' or user1['gender_pref'] == user2['gender_pref']
    return country_match and gender_match


def find_match():
    """Найти пару из Redis очереди"""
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

    # Удаляем из очереди
    redis_client.lrem(QUEUE_KEY, 1, sid1)
    redis_client.lrem(QUEUE_KEY, 1, sid2)

    # Удаляем из карты
    redis_client.hdel(USER_MAP_KEY, sid1, sid2)

    # Соединяем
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
    redis_client.lrem(QUEUE_KEY, 1, request.sid)
    redis_client.hdel(USER_MAP_KEY, request.sid)
    socketio.emit('partner_disconnected')


@socketio.on('hangup')
def handle_hangup():
    print(f"Hangup от {request.sid}")
    socketio.emit('partner_disconnected')
    redis_client.lrem(QUEUE_KEY, 1, request.sid)
    redis_client.hdel(USER_MAP_KEY, request.sid)


@socketio.on('chat_message')
def handle_chat_message(data):
    target = data.get('target')
    text = data.get('text')
    if target and text:
        socketio.emit('chat_message', {'text': text}, room=target, include_self=False)


@socketio.on('chat_message')
def handle_chat_message(data):
    target = data.get('target')
    text = data.get('text')
    if target:
        emit('chat_message', {'text': text}, to=target, include_self=False)
        print(f"Чат сообщение к {target}: {text}")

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