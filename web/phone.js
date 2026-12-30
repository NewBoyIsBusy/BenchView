'use strict';

const el = id => document.getElementById(id);
const live = el('live');
const canStream = !!(window.isSecureContext && navigator.mediaDevices && navigator.mediaDevices.getUserMedia);
const huawei = /HarmonyOS|OpenHarmony|HUAWEI|HuaweiBrowser|ArkWeb/i.test(navigator.userAgent);
const token = (() => {
  const key = 'benchview.camera';
  const fragment = location.hash.slice(1);
  try {
    if (!fragment) return sessionStorage.getItem(key) || '';
    sessionStorage.setItem(key, fragment);
    history.replaceState(null, '', location.pathname);
  } catch (_) { /* Embedded browsers may disable storage. Keep the original link usable. */ }
  return fragment;
})();
const auth = {Authorization: 'Bearer ' + token};
let computer = '', maxBytes = 0, online = false, checking = false;
let pending = null, busy = false, thumbnail = '';
let current = null, facing = 'environment';

function updateControls() {
  el('name').disabled = busy;
  el('retry').disabled = busy || !online;
  el('start').disabled = !online || !canStream || busy || !!current;
  el('flip').disabled = busy || !current || !current.ready;
  el('shutter').disabled = busy || !online || !current || !current.ready;
  for (const id of ['camera', 'album']) {
    const input = el(id);
    input.disabled = busy || !online;
    input.parentElement.classList.toggle('disabled', input.disabled);
  }
}

function notice(text) {
  el('notice').hidden = !text;
  el('notice').textContent = text;
}

function connection(ok, message, expired = false) {
  online = ok;
  el('connection').className = ok ? 'online' : 'offline';
  el('connection').textContent = ok ? '已连接' : expired ? '未配对' : '连接中断';
  el('target').textContent = ok ? '保存到 ' + computer : message;
  if (!ok && current) closeCamera();
  updateControls();
}

async function check() {
  if (checking || document.hidden) return;
  if (!token) {
    connection(false, '请从电脑的手机拍照页面重新扫码', true);
    return;
  }
  checking = true;
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 5000);
  try {
    const response = await fetch('/phone/status', {headers: auth, cache: 'no-store', signal: controller.signal});
    const status = await response.json();
    if (!response.ok || !status.ok) {
      connection(false, status.error || '请在电脑上重新扫码配对', true);
      return;
    }
    computer = status.computer || location.hostname;
    maxBytes = status.max_bytes;
    connection(true);
  } catch (_) {
    connection(false, '请检查电脑上的拍照服务和 Wi-Fi，页面会自动重连');
  } finally {
    clearTimeout(timer);
    checking = false;
  }
}

// Capture a single complete camera frame. The stream is reduced only for live preview.
function jpeg(limit, quality) {
  const width = live.videoWidth, height = live.videoHeight;
  if (!width || !height || live.readyState < 2) return Promise.reject(new Error('相机画面还未就绪，请稍后再试'));
  const factor = Math.min(1, limit / Math.max(width, height));
  const canvas = document.createElement('canvas');
  canvas.width = Math.round(width * factor);
  canvas.height = Math.round(height * factor);
  canvas.getContext('2d', {alpha: false}).drawImage(live, 0, 0, canvas.width, canvas.height);
  return new Promise((resolve, reject) => canvas.toBlob(blob => {
    canvas.width = canvas.height = 0;
    if (blob) resolve(blob);
    else reject(new Error('无法生成照片，请改用系统拍照'));
  }, 'image/jpeg', quality));
}

function feedState(text, active) {
  el('sending').textContent = text;
  el('sending').classList.toggle('active', active);
}

async function sendFrame(camera) {
  if (current !== camera || document.hidden) return;
  const start = performance.now();
  let timeout;
  try {
    el('resolution').textContent = live.videoWidth + ' × ' + live.videoHeight;
    const frame = await jpeg(800, .65);
    if (current !== camera) return;
    if (frame.size > 512 * 1024) throw new Error();
    camera.controller = new AbortController();
    timeout = setTimeout(() => camera.controller.abort(), 3000);
    const response = await fetch('/phone/frame', {
      method: 'POST', headers: {...auth, 'Content-Type': 'image/jpeg'},
      body: frame, signal: camera.controller.signal
    });
    if (!response.ok) throw new Error();
    if (current === camera) feedState('● 电脑同步中', true);
  } catch (_) {
    if (current === camera) feedState('画面重连中', false);
  } finally {
    clearTimeout(timeout);
    if (current === camera) {
      camera.timer = setTimeout(() => sendFrame(camera), Math.max(20, 200 - (performance.now() - start)));
    }
  }
}

function closeCamera() {
  if (!current) return;
  const camera = current;
  current = null;
  clearTimeout(camera.timer);
  if (camera.controller) camera.controller.abort();
  if (camera.stream) camera.stream.getTracks().forEach(track => track.stop());
  live.srcObject = null;
  live.hidden = el('feed').hidden = el('cameraTools').hidden = true;
  el('intro').hidden = false;
  document.body.classList.remove('activeCamera');
  updateControls();
  if (camera.ready) fetch('/phone/stop', {method: 'POST', headers: auth, keepalive: true}).catch(() => {});
}

async function requestCamera(side) {
  // Some mobile Web engines accept the facing direction but not a size hint.
  // Do not retry permission denials, or request the microphone.
  const direction = {facingMode: {ideal: side}};
  const presets = [{...direction, width: {ideal: 1920}, height: {ideal: 1080}}, direction, true];
  for (const video of presets) {
    try {
      return await navigator.mediaDevices.getUserMedia({audio: false, video});
    } catch (error) {
      if (video === true || !['OverconstrainedError','ConstraintNotSatisfiedError','TypeError','NotSupportedError'].includes(error.name))
        throw error;
    }
  }
}

async function startCamera(side) {
  if (!online || !canStream || busy || document.hidden) return;
  closeCamera();
  const camera = current = {ready: false};
  notice('');
  document.body.classList.add('activeCamera');
  el('intro').hidden = true;
  live.hidden = el('feed').hidden = el('cameraTools').hidden = false;
  el('resolution').textContent = '';
  feedState('正在开启相机…', false);
  updateControls();
  try {
    const stream = await requestCamera(side);
    if (current !== camera) {
      stream.getTracks().forEach(track => track.stop());
      return;
    }
    camera.stream = stream;
    const track = stream.getVideoTracks()[0];
    track.onended = () => {
      if (current !== camera) return;
      closeCamera();
      notice('相机已暂停，需要时请重新开启。');
    };
    facing = track.getSettings ? track.getSettings().facingMode || side : side;
    live.srcObject = stream;
    live.muted = true;
    await live.play();
    if (current !== camera) return;
    camera.ready = true;
    updateControls();
    sendFrame(camera);
  } catch (error) {
    if (current !== camera) return;
    closeCamera();
    notice(error.name === 'NotAllowedError'
      ? huawei ? '请允许华为浏览器使用相机，并在「我的 → 设置 → 网站设置」中允许此站点访问相机。' :
        '请在浏览器的网站设置中允许相机访问，或使用下方的系统拍照。'
      : '无法开启相机。请关闭占用相机的应用后重试，或使用下方的系统拍照。');
  }
}

function result(text, detail, error = false) {
  el('result').hidden = false;
  el('result').classList.toggle('error', error);
  el('message').textContent = text;
  el('detail').textContent = detail;
}

function upload(item) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open('POST', '/phone/photo');
    xhr.timeout = 120000;
    xhr.responseType = 'json';
    xhr.setRequestHeader('Authorization', auth.Authorization);
    xhr.setRequestHeader('Content-Type', item.file.type || 'application/octet-stream');
    xhr.setRequestHeader('X-Photo-Id', item.id);
    xhr.setRequestHeader('X-Photo-Name', encodeURIComponent(el('name').value.trim()));
    xhr.upload.onprogress = event => {
      if (event.lengthComputable) el('progress').value = 100 * event.loaded / event.total;
    };
    xhr.onload = () => {
      if (xhr.status >= 200 && xhr.status < 300 && xhr.response && xhr.response.ok) resolve(xhr.response.photo);
      else reject(new Error((xhr.response && xhr.response.error) || '电脑未能保存照片，请检查连接后重试'));
    };
    xhr.onerror = xhr.ontimeout = () => reject(new Error('未收到电脑确认，请检查 Wi-Fi 后重新发送'));
    xhr.send(item.file);
  });
}

async function sendPhoto() {
  if (busy || !pending) return;
  busy = true;
  updateControls();
  el('retry').hidden = true;
  el('progress').hidden = false;
  el('progress').value = 0;
  result('正在发送到电脑…', '请保持此页面打开');
  try {
    const photo = await upload(pending);
    result('已保存到电脑', photo.name + ' · ' + photo.width + ' × ' + photo.height);
    pending = null;
    el('name').value = '';
  } catch (error) {
    result('照片尚未确认保存', error.message, true);
    el('retry').hidden = false;
    check();
  } finally {
    el('progress').hidden = true;
    busy = false;
    updateControls();
  }
}

function selectPhoto(file) {
  if (!file || busy) return;
  pending = null;
  el('retry').hidden = true;
  const preview = el('preview');
  if (thumbnail) URL.revokeObjectURL(thumbnail);
  preview.onerror = () => { preview.hidden = true; };
  preview.hidden = false;
  preview.src = thumbnail = URL.createObjectURL(file);
  if (maxBytes && file.size > maxBytes) {
    result('照片过大', '请选择不超过 ' + Math.floor(maxBytes / 1048576) + ' MB 的照片', true);
    return;
  }
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  const id = Array.from(bytes, n => n.toString(16).padStart(2, '0')).join('');
  pending = {id, file};
  sendPhoto();
}

el('shutter').onclick = async () => {
  if (busy || !current || !current.ready) return;
  busy = true;
  updateControls();
  notice('');
  let photo;
  try {
    photo = await jpeg(Infinity, .97);
  } catch (error) {
    notice(error.message);
  } finally {
    busy = false;
    updateControls();
  }
  if (photo) selectPhoto(photo);
};
el('start').onclick = () => startCamera(facing);
el('stop').onclick = closeCamera;
el('flip').onclick = () => startCamera(facing === 'environment' ? 'user' : 'environment');
el('retry').onclick = sendPhoto;
for (const id of ['camera', 'album']) {
  const input = el(id);
  input.onclick = () => {
    closeCamera();
    if (canStream) notice('');
    input.value = '';
  };
  input.onchange = () => selectPhoto(input.files[0]);
}
if (!canStream) {
  el('start').hidden = true;
  el('title').textContent = '在手机上拍照';
  el('tip').textContent = '按快门并确认后，原图自动传到电脑';
  el('capture').classList.add('primary');
  notice(location.protocol === 'http:'
    ? '系统拍照通过 HTTP 明文传送，请使用可信 Wi-Fi。电脑同步取景需另扫「实时取景」二维码。'
    : '当前页面无法取景，请在系统浏览器中打开。鸿蒙请用华为浏览器，也可使用系统拍照或从相册选择。');
}
document.addEventListener('visibilitychange', () => {
  if (document.hidden) closeCamera();
  else check();
});
window.addEventListener('pagehide', closeCamera);
window.addEventListener('hashchange', () => {
  if (location.hash && location.hash.slice(1) !== token) location.reload();
});
window.addEventListener('online', check);
check();
setInterval(check, 6000);
