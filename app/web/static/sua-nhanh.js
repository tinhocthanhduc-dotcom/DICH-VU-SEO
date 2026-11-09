// Sửa nhanh ảnh web trên phiếu Xưởng ảnh (như màn Sửa ảnh của app Thành Đức).
// Kéo ảnh để dời, lăn chuột / chụm 2 ngón để phóng to, thanh trượt phóng và xoay, nút xoay 90°, lật, căn giữa tự động.
// Logo: kéo để dời, kéo ô vuông ở góc dưới phải để phóng to / thu nhỏ. Công thức khớp app/image_frame.py.
(function () {
  var root = document.querySelector('[data-sn]');
  if (!root) return;
  var frame = root.querySelector('[data-sn-frame]'), img = root.querySelector('[data-sn-img]');
  var logo = root.querySelector('[data-sn-logo]'), handle = root.querySelector('[data-sn-handle]');
  var out = root.querySelector('input[name=frame]'), zIn = root.querySelector('[data-sn-z]'), rIn = root.querySelector('[data-sn-r]');
  var zOut = root.querySelector('[data-sn-zv]'), rOut = root.querySelector('[data-sn-rv]'), logoOn = root.querySelector('[data-sn-logo-on]');
  var W0 = +root.dataset.w || 1, H0 = +root.dataset.h || 1;
  var DEF_LOGO = { on: true, x: 0.8, y: 0.84, w: 0.16 };
  function blank() { return { z: 1, r: 0, x: 0, y: 0, q: 0, f: false, tu: false, logo: Object.assign({}, DEF_LOGO) }; }
  var saved = {};
  try { saved = JSON.parse(root.dataset.frame || '{}') || {}; } catch (e) { saved = {}; }
  var s = Object.assign(blank(), saved);
  s.logo = Object.assign({}, DEF_LOGO, saved.logo || {});
  if (!logo) s.logo.on = false;
  var bg = '#fff', box = null;
  frame.style.aspectRatio = W0 + ' / ' + H0;

  function save() { out.value = JSON.stringify(s); }
  function draw() {
    var W = frame.clientWidth, H = frame.clientHeight, nw = img.naturalWidth, nh = img.naturalHeight;
    if (!W || !H || !nw || !nh) return;
    var iw = s.q % 2 ? nh : nw, ih = s.q % 2 ? nw : nh, k = Math.min(W / iw, H / ih) * s.z;
    img.style.width = (nw * k) + 'px'; img.style.height = (nh * k) + 'px';
    img.style.left = (W / 2 + s.x * W) + 'px'; img.style.top = (H / 2 + s.y * H) + 'px';
    img.style.transform = 'translate(-50%,-50%) rotate(' + s.r + 'deg) scaleX(' + (s.f ? -1 : 1) + ') rotate(' + (s.q * 90) + 'deg)';
    frame.style.background = bg;
    zIn.value = Math.round(s.z * 100); zOut.textContent = Math.round(s.z * 100) + '%';
    rIn.value = s.r; rOut.textContent = (s.r > 0 ? '+' : '') + s.r + '°';
    if (logo) {
      logo.hidden = !s.logo.on;
      logo.style.left = (s.logo.x * 100) + '%'; logo.style.top = (s.logo.y * 100) + '%';
      logo.style.width = (s.logo.w * 100) + '%';
      if (logoOn) logoOn.checked = s.logo.on;
    }
  }
  function analyse() {  // màu nền và khung sản phẩm (bỏ viền mảnh sát mép ảnh)
    try {
      var c = document.createElement('canvas'), n = 200, nw = img.naturalWidth, nh = img.naturalHeight;
      var iw = s.q % 2 ? nh : nw, ih = s.q % 2 ? nw : nh, k = Math.min(1, n / Math.max(iw, ih));
      c.width = Math.max(1, Math.round(iw * k)); c.height = Math.max(1, Math.round(ih * k));
      var g = c.getContext('2d');
      g.fillStyle = '#fff'; g.fillRect(0, 0, c.width, c.height);
      g.translate(c.width / 2, c.height / 2); if (s.f) g.scale(-1, 1); g.rotate(s.q * Math.PI / 2);
      g.drawImage(img, -nw * k / 2, -nh * k / 2, nw * k, nh * k);
      var d = g.getImageData(0, 0, c.width, c.height).data, w = c.width, h = c.height, x, y, i;
      var e = Math.max(1, Math.round(Math.min(w, h) * 0.03)), ch = [[], [], []];
      for (y = 0; y < h; y++) for (x = 0; x < w; x++) if (x < e || y < e || x >= w - e || y >= h - e) { i = (y * w + x) * 4; ch[0].push(d[i]); ch[1].push(d[i + 1]); ch[2].push(d[i + 2]); }
      var b = ch.map(function (a) { a.sort(function (p, q) { return p - q; }); return a[a.length >> 1]; });
      if (Math.min(b[0], b[1], b[2]) >= 235) b = [255, 255, 255];
      bg = 'rgb(' + b.join(',') + ')';
      var m = Math.max(2, Math.round(Math.min(w, h) * 0.02)), rows = new Array(h).fill(0), cols = new Array(w).fill(0);
      for (y = m; y < h - m; y++) for (x = m; x < w - m; x++) {
        i = (y * w + x) * 4;
        if (0.299 * Math.abs(d[i] - b[0]) + 0.587 * Math.abs(d[i + 1] - b[1]) + 0.114 * Math.abs(d[i + 2] - b[2]) > 32) { rows[y]++; cols[x]++; }
      }
      var ok = function (v) { return v >= 2; };
      var y0 = rows.findIndex(ok), x0 = cols.findIndex(ok);
      var y1 = h - 1 - rows.slice().reverse().findIndex(ok), x1 = w - 1 - cols.slice().reverse().findIndex(ok);
      box = (y0 < 0 || x0 < 0 || (x1 - x0) * (y1 - y0) < 0.01 * w * h) ? null
        : { x0: x0 / k, y0: y0 / k, x1: (x1 + 1) / k, y1: (y1 + 1) / k, iw: iw, ih: ih };
      return true;
    } catch (err) { return false; }
  }
  function autoCenter() {
    s.r = 0;
    if (!analyse()) { s.tu = true; save(); draw(); return; }  // không đo được trên máy: máy chủ tự căn khi ghép
    s.tu = false;
    if (!box) { s.z = 1; s.x = 0; s.y = 0; }
    else {
      var W = W0 * 1000, H = H0 * 1000, s0 = Math.min(W / box.iw, H / box.ih);
      var k = 0.9 * Math.min(W / (box.x1 - box.x0), H / (box.y1 - box.y0));
      s.z = Math.max(0.2, Math.min(5, k / s0));
      s.x = -((box.x0 + box.x1) / 2 - box.iw / 2) * k / W;
      s.y = -((box.y0 + box.y1) / 2 - box.ih / 2) * k / H;
    }
    save(); draw();
  }

  img.addEventListener('load', function () {
    analyse();
    if (!saved.z && !saved.tu) autoCenter(); else draw();  // chưa chỉnh lần nào: căn giữa sẵn cho anh xem
  });
  if (img.complete && img.naturalWidth) img.dispatchEvent(new Event('load'));

  root.addEventListener('click', function (e) {
    var t = e.target.closest('[data-sn-act]');
    if (!t) return;
    var act = t.dataset.snAct;
    if (act === 'q-') s.q = (s.q + 3) % 4; else if (act === 'q+') s.q = (s.q + 1) % 4;
    else if (act === 'f') s.f = !s.f;
    else if (act === 'auto') return autoCenter();
    else if (act === 'reset') { var on = s.logo.on; s = blank(); s.logo.on = on; }
    else if (act === 'logo-reset') s.logo = Object.assign({}, DEF_LOGO);
    s.tu = false; save(); draw();
  });
  zIn.addEventListener('input', function () { s.z = zIn.value / 100; s.tu = false; save(); draw(); });
  rIn.addEventListener('input', function () { s.r = parseFloat(rIn.value) || 0; s.tu = false; save(); draw(); });
  if (logoOn) logoOn.addEventListener('change', function () { s.logo.on = logoOn.checked; save(); draw(); });

  // Kéo: trên logo thì dời logo, trên ô góc logo thì đổi cỡ logo, chỗ khác thì dời ảnh. 2 ngón: phóng ảnh.
  var ptr = {}, start = null;
  function dist() { var v = Object.keys(ptr).map(function (k) { return ptr[k]; }); return Math.hypot(v[0].x - v[1].x, v[0].y - v[1].y); }
  frame.addEventListener('pointerdown', function (e) {
    frame.setPointerCapture(e.pointerId);
    ptr[e.pointerId] = { x: e.clientX, y: e.clientY };
    var mode = handle && handle.contains(e.target) ? 'size' : (logo && !logo.hidden && logo.contains(e.target) ? 'logo' : 'img');
    start = { mode: mode, x: s.x, y: s.y, z: s.z, lx: s.logo.x, ly: s.logo.y, lw: s.logo.w, px: e.clientX, py: e.clientY, d: Object.keys(ptr).length === 2 ? dist() : 0 };
    e.preventDefault();
  });
  frame.addEventListener('pointermove', function (e) {
    if (!ptr[e.pointerId] || !start) return;
    ptr[e.pointerId] = { x: e.clientX, y: e.clientY };
    var W = frame.clientWidth, H = frame.clientHeight, dx = (e.clientX - start.px) / W, dy = (e.clientY - start.py) / H;
    if (Object.keys(ptr).length === 2) {
      if (!start.d) { start.d = dist(); start.z = s.z; }
      s.z = Math.max(0.2, Math.min(5, start.z * dist() / start.d));
    } else if (start.mode === 'size') {
      s.logo.w = Math.max(0.04, Math.min(0.8, start.lw + dx));
    } else if (start.mode === 'logo') {
      s.logo.x = Math.max(-0.2, Math.min(0.98, start.lx + dx)); s.logo.y = Math.max(-0.2, Math.min(0.98, start.ly + dy));
    } else { s.x = start.x + dx; s.y = start.y + dy; }
    s.tu = false; save(); draw();
  });
  function up(e) { delete ptr[e.pointerId]; if (!Object.keys(ptr).length) start = null; }
  frame.addEventListener('pointerup', up); frame.addEventListener('pointercancel', up);
  frame.addEventListener('wheel', function (e) {
    e.preventDefault();
    s.z = Math.max(0.2, Math.min(5, s.z * (e.deltaY < 0 ? 1.05 : 1 / 1.05))); s.tu = false; save(); draw();
  }, { passive: false });
  window.addEventListener('resize', draw);
  save();
})();
