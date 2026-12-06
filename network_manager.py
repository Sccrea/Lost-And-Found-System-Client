import requests
import config

SERVER_URL = config.SERVER_URL


def request_verify():
    """requests 的 verify 参数：有自定义证书就用它，否则使用系统信任库。"""
    return config.SERVER_CERT_PATH or True

def get_lockers_status():
    resp = requests.get(f"{SERVER_URL}/api/lockers", params={'terminal_id': config.TERMINAL_ID}, timeout=5, verify=request_verify())
    resp.raise_for_status()
    data = resp.json()
    # 将 JSON 返回的字符串键转为整数键
    return {int(k): v for k, v in data.items()}

def store_item(locker_id, photo_path, category=None, confidence=None, store_name=None):
    """存物：上传照片、识别到的物品类别和数据，失败时抛出异常。

    服务端旧版本会忽略 item_category / item_confidence 两个附加字段，
    因此这里失败与否只取决于原有三个字段，向后兼容。
    """
    url = f"{SERVER_URL}/api/store"
    with open(photo_path, 'rb') as f:
        files = {'photo': f}
        data = {
            'terminal_id': config.TERMINAL_ID,
            'locker_id': locker_id
        }
        if category:
            data['item_category'] = category
        if confidence is not None:
            data['item_confidence'] = "%.3f" % confidence
        resp = requests.post(url, data=data, files=files, timeout=10, verify=request_verify())
        resp.raise_for_status()
        return resp.json()

def take_item(locker_id, taker_name):
    """取物：通知服务端更新记录，失败时抛出异常"""
    url = f"{SERVER_URL}/api/take"
    payload = {
        'terminal_id': config.TERMINAL_ID,
        'locker_id': locker_id,
        'taker_name': taker_name,
    }
    resp = requests.post(url, json=payload, timeout=5, verify=request_verify())
    resp.raise_for_status()
    return resp.json()

def recognize_face(image_bytes):
    """Send one camera frame to the server; returns the full diagnostic dict."""
    files = {"image": ("camera-frame.jpg", image_bytes, "image/jpeg")}
    resp = requests.post(
        f"{SERVER_URL}/api/face-recognize",
        files=files,
        timeout=60,
        verify=request_verify(),
    )
    resp.raise_for_status()
    return resp.json()

def get_photo_url(photo_name):
    """获取照片的完整URL"""
    return f"{SERVER_URL}/images/{photo_name}"

def heartbeat(lockers=None, locker_states=None):
    """上报心跳（含柜门列表与开关状态），返回服务端下发的待执行指令。"""
    payload = {
        'terminal_id': config.TERMINAL_ID,
        'location': config.LOCATION,
    }
    if lockers:
        payload['lockers'] = list(lockers)
    if locker_states:
        payload['locker_states'] = {str(k): v for k, v in locker_states.items()}
    resp = requests.post(f"{SERVER_URL}/api/heartbeat", json=payload, timeout=5,
                         verify=request_verify())
    resp.raise_for_status()
    return resp.json()

def report_command(command_id, ok, message=''):
    """回报远程指令的执行结果。"""
    payload = {'id': command_id, 'ok': bool(ok), 'message': message}
    resp = requests.post(f"{SERVER_URL}/api/command-result", json=payload, timeout=5,
                         verify=request_verify())
    resp.raise_for_status()
    return resp.json()

def register_terminal():
    url = f"{SERVER_URL}/api/register"
    payload = {
        'terminal_id': config.TERMINAL_ID,
        'location': config.LOCATION
    }
    resp = requests.post(url, json=payload, timeout=5, verify=request_verify())
    resp.raise_for_status()
    return resp.json()
