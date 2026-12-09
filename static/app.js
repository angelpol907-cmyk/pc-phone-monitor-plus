const $ = id => document.getElementById(id);

function setRing(id, value) {
  const v = Math.max(0, Math.min(100, Number(value) || 0));
  $(id).style.setProperty('--value', v + '%');
}

function setBar(id, value) {
  $(id).style.width = Math.max(0, Math.min(100, Number(value) || 0)) + '%';
}

function num(v) {
  return Number(v).toFixed(0);
}

let toastTimer = null;
function showToast(msg, isError = false) {
  const t = $('toast');
  t.textContent = msg;
  t.style.borderColor = isError ? '#ff4d6d' : '#19e5a0';
  t.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { t.hidden = true; }, 2800);
}

// === Переключение вкладок и свайп влево/вправо ===
let currentTab = 0;
const totalTabs = 3;
const tabSubtitles = [
  'Показатели обновляются автоматически',
  'Нажмите на приложение для запуска на ПК',
  'Управление питанием и блокировкой ПК'
];

function goToTab(index) {
  currentTab = Math.max(0, Math.min(totalTabs - 1, index));
  $('tabsTrack').style.transform = `translateX(-${currentTab * (100 / totalTabs)}%)`;
  document.querySelectorAll('.tab-btn').forEach((btn, idx) => {
    btn.classList.toggle('active', idx === currentTab);
  });
  $('tabSubtitle').textContent = tabSubtitles[currentTab];
}

document.querySelectorAll('.tab-btn').forEach(btn => {
  btn.addEventListener('click', () => goToTab(Number(btn.dataset.tab)));
});

// Свайп между 3 вкладками
(function initTabSwipe() {
  const viewport = $('tabsViewport');
  let startX = 0;
  let startY = 0;
  let horizontalScrollEl = null;

  viewport.addEventListener('touchstart', e => {
    if (e.touches.length !== 1) return;
    startX = e.touches[0].clientX;
    startY = e.touches[0].clientY;
    horizontalScrollEl = e.target.closest('#monitorGrid, #appsGrid');
  }, { passive: true });

  viewport.addEventListener('touchend', e => {
    if (e.changedTouches.length !== 1) return;
    const dx = e.changedTouches[0].clientX - startX;
    const dy = e.changedTouches[0].clientY - startY;

    // Игнорируем вертикальный скролл и короткие касания
    if (Math.abs(dx) < 55 || Math.abs(dx) < Math.abs(dy) * 1.3) return;

    // Если свайп начался внутри горизонтальной ленты карточек:
    // переключаем вкладку только на краях ленты, чтобы не мешать пролистыванию карточек
    if (horizontalScrollEl && horizontalScrollEl.scrollWidth > horizontalScrollEl.clientWidth + 6) {
      const atStart = horizontalScrollEl.scrollLeft <= 5;
      const atEnd = horizontalScrollEl.scrollLeft + horizontalScrollEl.clientWidth >= horizontalScrollEl.scrollWidth - 5;
      if (dx < 0 && !atEnd) return;
      if (dx > 0 && !atStart) return;
    }

    if (dx < 0) goToTab(currentTab + 1);
    else goToTab(currentTab - 1);
  }, { passive: true });
})();

// Индикатор-точки для горизонтального пролистывания карточек (в 2 строки)
(function initMonitorDots() {
  const grid = $('monitorGrid');
  const dotsWrap = $('monitorDots');
  const dots = document.querySelectorAll('#monitorDots .dot');

  function updateDotsVisibility() {
    const hasOverflow = grid.scrollWidth > grid.clientWidth + 6;
    dotsWrap.style.visibility = hasOverflow ? 'visible' : 'hidden';
  }

  window.addEventListener('resize', updateDotsVisibility);
  setTimeout(updateDotsVisibility, 50);

  grid.addEventListener('scroll', () => {
    const maxScroll = Math.max(1, grid.scrollWidth - grid.clientWidth);
    const ratio = grid.scrollLeft / maxScroll;
    const activeIdx = Math.min(dots.length - 1, Math.round(ratio * (dots.length - 1)));
    dots.forEach((d, i) => d.classList.toggle('active', i === activeIdx));
  }, { passive: true });

  dots.forEach(dot => {
    dot.addEventListener('click', () => {
      const idx = Number(dot.dataset.slide);
      const maxScroll = grid.scrollWidth - grid.clientWidth;
      grid.scrollTo({ left: (maxScroll / (dots.length - 1)) * idx, behavior: 'smooth' });
    });
  });
})();

// === Запуск приложений ===
document.querySelectorAll('.app-card').forEach(card => {
  card.addEventListener('click', async () => {
    const appId = card.dataset.app;
    try {
      const r = await fetch('/api/launch', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ app: appId })
      });
      if (r.status === 401) { location.href = '/login'; return; }
      const d = await r.json();
      showToast(d.message || 'Готово', !d.ok);
    } catch (e) {
      showToast('Ошибка связи с компьютером', true);
    }
  });
});

// === Управление питанием с подтверждением ===
let pendingPowerAction = null;
const actionLabels = {
  restart: { title: 'Перезагрузить компьютер?', text: 'Все несохранённые данные в открытых программах могут быть потеряны.' },
  shutdown: { title: 'Выключить компьютер?', text: 'Компьютер завершит работу и отключится через 3 секунды.' }
};

async function executePower(action) {
  try {
    const r = await fetch('/api/power', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ action })
    });
    if (r.status === 401) { location.href = '/login'; return; }
    const d = await r.json();
    showToast(d.message || 'Команда отправлена', !d.ok);
  } catch (e) {
    showToast('Ошибка связи с компьютером', true);
  }
}

document.querySelectorAll('.power-card').forEach(card => {
  card.addEventListener('click', () => {
    const action = card.dataset.power;
    const needConfirm = card.dataset.confirm === 'true';
    if (!needConfirm) {
      executePower(action);
      return;
    }
    pendingPowerAction = action;
    const info = actionLabels[action] || { title: 'Подтвердить действие?', text: '' };
    $('modalTitle').textContent = info.title;
    $('modalText').textContent = info.text;
    $('confirmModal').hidden = false;
  });
});

$('modalCancel').addEventListener('click', () => {
  pendingPowerAction = null;
  $('confirmModal').hidden = true;
});

$('modalConfirm').addEventListener('click', () => {
  const act = pendingPowerAction;
  pendingPowerAction = null;
  $('confirmModal').hidden = true;
  if (act) executePower(act);
});

// История, быстрый просмотр процессов и контроль предупреждений
const history = [];
let refreshPaused = false;
let previousAlerts = new Set();
const chart = $('historyChart');

function formatUptime(seconds) {
  const days = Math.floor(seconds / 86400);
  const hours = Math.floor((seconds % 86400) / 3600);
  const minutes = Math.floor((seconds % 3600) / 60);
  return `${days ? `${days} д ` : ''}${hours} ч ${minutes} мин`;
}

function drawHistory() {
  if (!chart) return;
  const rect = chart.getBoundingClientRect();
  if (!rect.width) return;
  const ratio = window.devicePixelRatio || 1;
  chart.width = Math.round(rect.width * ratio);
  chart.height = Math.round(150 * ratio);
  const ctx = chart.getContext('2d');
  ctx.scale(ratio, ratio);
  const width = rect.width;
  const height = 150;
  const pad = { top: 10, right: 8, bottom: 18, left: 28 };
  const plotWidth = width - pad.left - pad.right;
  const plotHeight = height - pad.top - pad.bottom;

  ctx.clearRect(0, 0, width, height);
  ctx.font = '9px Manrope, sans-serif';
  ctx.textAlign = 'right';
  [0, 25, 50, 75, 100].forEach(value => {
    const y = pad.top + plotHeight * (1 - value / 100);
    ctx.strokeStyle = '#282d49';
    ctx.beginPath(); ctx.moveTo(pad.left, y); ctx.lineTo(width - pad.right, y); ctx.stroke();
    ctx.fillStyle = '#858ba9';
    ctx.fillText(String(value), pad.left - 6, y + 3);
  });

  const series = [
    { key: 'cpu', color: '#28a7ff' },
    { key: 'ram', color: '#19e5a0' }
  ];
  series.forEach(line => {
    if (!history.length) return;
    ctx.beginPath();
    history.forEach((point, index) => {
      const x = pad.left + (history.length === 1 ? 0 : (index / 59) * plotWidth);
      const y = pad.top + plotHeight * (1 - point[line.key] / 100);
      if (index === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
    });
    ctx.strokeStyle = line.color;
    ctx.lineWidth = 2;
    ctx.lineJoin = 'round';
    ctx.stroke();
  });
}

function renderProcesses(processes) {
  const list = $('processList');
  list.replaceChildren();
  if (!processes || !processes.length) {
    const empty = document.createElement('p');
    empty.className = 'empty-state';
    empty.textContent = 'Нет доступных данных';
    list.appendChild(empty);
    return;
  }
  processes.forEach(proc => {
    const row = document.createElement('div');
    row.className = 'process-row';
    const identity = document.createElement('div');
    identity.className = 'process-identity';
    const name = document.createElement('b');
    name.textContent = proc.name;
    name.title = proc.name;
    const pid = document.createElement('small');
    pid.textContent = `PID ${proc.pid}`;
    identity.append(name, pid);
    const meter = document.createElement('div');
    meter.className = 'process-meter';
    const fill = document.createElement('span');
    fill.style.width = `${Math.min(100, Math.max(2, proc.memory_percent))}%`;
    meter.appendChild(fill);
    const usage = document.createElement('strong');
    usage.textContent = `${proc.memory_mb} MB`;
    row.append(identity, meter, usage);
    list.appendChild(row);
  });
}

const soundBars = $('soundBars');
for (let index = 0; index < 24; index += 1) {
  const bar = document.createElement('span');
  bar.className = 'sound-bar';
  bar.style.setProperty('--bar-index', index);
  bar.style.setProperty('--bar-hue', 185 + index * 4);
  soundBars.appendChild(bar);
}

function renderAudio(audio) {
  if (!audio) return;
  $('audioStatus').textContent = audio.status || 'Нет данных аудиовизуализатора';
  $('audioBadge').textContent = !audio.available ? 'НЕТ АУДИО' :
    !audio.spotify ? 'ОЖИДАНИЕ' : audio.playing ? 'ИГРАЕТ' : 'ПАУЗА';
  $('audioBadge').classList.toggle('audio-active', Boolean(audio.playing));
  soundBars.querySelectorAll('.sound-bar').forEach((bar, index) => {
    const value = Number(audio.bars && audio.bars[index]) || 0;
    bar.style.height = `${Math.max(4, value)}%`;
    bar.classList.toggle('is-playing', Boolean(audio.playing));
  });
}

function checkAlerts(data) {
  const alerts = [];
  if (data.cpu.load >= 90) alerts.push(['cpu', 'Высокая загрузка процессора']);
  if (data.ram.percent >= 90) alerts.push(['ram', 'Оперативная память почти заполнена']);
  if (data.cpu.temperature != null && data.cpu.temperature >= 85) alerts.push(['temp', 'Высокая температура процессора']);
  if (data.disk.percent >= 95) alerts.push(['disk', 'На системном диске почти закончилось место']);
  const current = new Set(alerts.map(item => item[0]));
  const newAlert = alerts.find(item => !previousAlerts.has(item[0]));
  if (newAlert) showToast(`⚠ ${newAlert[1]}`, true);
  previousAlerts = current;
}

$('pauseRefresh').addEventListener('click', () => {
  refreshPaused = !refreshPaused;
  $('pauseRefresh').textContent = refreshPaused ? '▶ Продолжить' : 'Ⅱ Пауза';
  $('pauseRefresh').setAttribute('aria-pressed', String(refreshPaused));
  $('updated').textContent = refreshPaused ? 'Обновление приостановлено' : 'Обновление возобновлено';
  if (!refreshPaused) refresh();
});
$('clearHistory').addEventListener('click', () => {
  history.length = 0;
  drawHistory();
});
window.addEventListener('resize', drawHistory);

// === Обновление мониторинга ===
async function refresh() {
  if (refreshPaused) return;
  try {
    const r = await fetch('/api/stats', { cache: 'no-store' });
    if (r.status === 401) { location.href = '/login'; return; }
    const d = await r.json();

    $('clock').textContent = d.time;
    $('pcname').textContent = d.hostname;
    $('uptimeValue').textContent = formatUptime(d.uptime_seconds || 0);
    if (d.battery && d.battery.available) {
      const powerState = d.battery.plugged ? ' · зарядка' : ' · от батареи';
      $('batteryValue').textContent = `${d.battery.percent}%${powerState}`;
    } else {
      $('batteryValue').textContent = 'Стационарный ПК';
    }

    // CPU
    $('cpuLoad').textContent = num(d.cpu.load) + '%';
    $('cpuCores').textContent = d.cpu.cores;
    $('cpuFoot').textContent = num(d.cpu.load) + '%';
    if (d.cpu.temperature !== null && d.cpu.temperature !== undefined) {
      $('cpuTemp').textContent = d.cpu.temperature + '°C';
      $('cpuTempExtra').textContent = d.cpu.temperature + '°C';
    } else {
      $('cpuTemp').textContent = '—°';
      $('cpuTempExtra').textContent = 'Недоступно';
    }
    setRing('cpuRing', d.cpu.load);
    setBar('cpuBar', d.cpu.load);

    // RAM
    $('ramLoad').textContent = num(d.ram.percent) + '%';
    $('ramUsed').textContent = d.ram.used + ' GB';
    $('ramTotal').textContent = 'ИЗ ' + d.ram.total + ' GB';
    $('ramFoot').textContent = num(d.ram.percent) + '%';
    setRing('ramRing', d.ram.percent);
    setBar('ramBar', d.ram.percent);

    // Disk
    $('diskLoad').textContent = num(d.disk.percent) + '%';
    $('diskUsed').textContent = d.disk.used + ' / ' + d.disk.total + ' GB';
    $('diskFoot').textContent = num(d.disk.percent) + '%';
    setBar('diskBar', d.disk.percent);

    // Network speed & total
    $('downSpeed').textContent = d.network.down_speed;
    $('upSpeed').textContent = d.network.up_speed;
    $('sent').textContent = d.network.sent + ' MB';
    $('received').textContent = d.network.received + ' MB';

    // GPU NVIDIA
    if (d.gpu.available) {
      $('gpuLoad').textContent = d.gpu.load + '%';
      $('gpuTemp').textContent = d.gpu.temperature + '°C';
      $('gpuClock').textContent = 'Частота: ' + d.gpu.clock + ' MHz';
      $('gpuName').textContent = d.gpu.name;
      $('gpuMem').textContent = d.gpu.memory_used + ' / ' + d.gpu.memory_total + ' MB';
      setRing('gpuRing', d.gpu.load);
      setBar('gpuBar', d.gpu.load);
    } else {
      $('gpuLoad').textContent = '—';
      $('gpuTemp').textContent = '—°';
      $('gpuName').textContent = d.gpu.name || 'Нет данных';
    }

    history.push({ cpu: Number(d.cpu.load) || 0, ram: Number(d.ram.percent) || 0 });
    if (history.length > 60) history.shift();
    drawHistory();
    renderProcesses(d.top_processes);
    renderAudio(d.audio);
    checkAlerts(d);
    $('updated').textContent = 'Обновлено: ' + d.time;
  } catch (e) {
    $('updated').textContent = 'Нет связи с компьютером';
  }
}

refresh();
setInterval(refresh, 1000);
