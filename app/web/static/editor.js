/* Trình sửa ảnh (Xưởng ảnh, Thư viện). Vẽ bằng Fabric.js 5.3 ngay trên trình duyệt; máy chủ chỉ lưu bản mới và chạy
   AI sửa ảnh (tách nền, làm đẹp). Tọa độ các lớp tính theo điểm ảnh của khung (W × H) = cỡ ảnh khi lưu. */
(function () {
  'use strict';
  var cfg = JSON.parse(document.getElementById('ed-data').textContent);
  var $ = function (id) { return document.getElementById(id); };
  var root = $('ed'), wrap = $('ed-wrap');
  var PROPS = ['name', 'visible', 'selectable', 'evented', 'lockMovementX', 'lockMovementY'];
  var FONT = '"Be Vietnam Pro", Arial, sans-serif';
  var HIST_MAX = 40;

  fabric.Object.prototype.set({ transparentCorners: false, cornerColor: '#2563eb', cornerStrokeColor: '#fff',
    borderColor: '#2563eb', cornerSize: 11, padding: 0 });
  fabric.filterBackend = new fabric.Canvas2dFilterBackend(); // ảnh lớn (tới 2400 px) không bị cắt như WebGL

  var canvas = new fabric.Canvas('ed-canvas', { preserveObjectStacking: true, stopContextMenu: true,
    fireRightClick: false, enableRetinaScaling: true });
  var W = 0, H = 0, bg = '#ffffff', mode = 'select', tool = '';
  var page = null, cropRect = null, cropRatio = 0;
  var hist = [], future = [], restoring = false, saving = false, dirty = false;

  // ---------- Khung (trang) ----------
  function setDoc(w, h, color) {
    W = Math.max(1, Math.round(w)); H = Math.max(1, Math.round(h)); bg = color || bg;
    if (page) canvas.remove(page);
    page = new fabric.Rect({ left: 0, top: 0, width: W, height: H, fill: bg, selectable: false, evented: false,
      excludeFromExport: true, hoverCursor: 'default', objectCaching: false });
    page.isPage = true;
    canvas.insertAt(page, 0);
    canvas.clipPath = new fabric.Rect({ left: 0, top: 0, width: W, height: H, absolutePositioned: true });
    $('d-w').value = W; $('d-h').value = H; $('d-bg').value = bg;
    canvas.requestRenderAll();
    showDims();
  }
  function layers() { return canvas.getObjects().filter(function (o) { return !o.isPage && o !== cropRect; }); }
  function mainImage() {
    var a = canvas.getActiveObject();
    if (a && a.type === 'image') return a;
    var imgs = layers().filter(function (o) { return o.type === 'image'; });
    return imgs.length ? imgs[0] : null;
  }

  // ---------- Khung nhìn ----------
  function resize() {
    canvas.setWidth(wrap.clientWidth); canvas.setHeight(wrap.clientHeight);
  }
  function zoom() { return canvas.getZoom(); }
  function fit() {
    resize();
    var cw = canvas.getWidth(), ch = canvas.getHeight();
    var z = Math.min((cw - 32) / W, (ch - 32) / H);
    z = Math.max(0.02, Math.min(z, 4));
    canvas.setViewportTransform([z, 0, 0, z, (cw - W * z) / 2, (ch - H * z) / 2]);
    afterZoom();
  }
  function zoomBy(k, pt) {
    var z = Math.max(0.02, Math.min(zoom() * k, 8));
    canvas.zoomToPoint(pt || new fabric.Point(canvas.getWidth() / 2, canvas.getHeight() / 2), z);
    afterZoom();
  }
  function afterZoom() {
    if (cropRect) cropRect.set('strokeWidth', 2 / zoom());
    if (canvas.isDrawingMode) brush();
    canvas.requestRenderAll();
    showDims();
  }
  function showDims() {
    $('ed-dims').textContent = 'Khung ' + W + ' × ' + H + ' px · xem ' + Math.round(zoom() * 100) + '%';
    if (document.activeElement !== $('z-pct')) $('z-pct').value = Math.round(zoom() * 100);
  }

  // ---------- Lịch sử, hoàn tác ----------
  function snapshot() {
    return JSON.stringify({ W: W, H: H, bg: bg, objects: layers().map(function (o) { return o.toObject(PROPS); }) });
  }
  function commit(label) {
    if (restoring) return;
    hist.push({ label: label, state: snapshot() });
    if (hist.length > HIST_MAX) hist.splice(1, 1); // giữ bước đầu (ảnh gốc) để luôn quay về được
    future = [];
    dirty = hist.length > 1;
    refresh();
  }
  function restore(state, done) {
    var s = JSON.parse(state);
    restoring = true;
    stopCrop(false);
    fabric.util.enlivenObjects(s.objects, function (objs) {
      canvas.discardActiveObject();
      layers().forEach(function (o) { canvas.remove(o); });
      setDoc(s.W, s.H, s.bg);
      objs.forEach(function (o) { canvas.add(o); });
      restoring = false;
      canvas.requestRenderAll();
      refresh();
      if (done) done();
    });
  }
  function undo() {
    if (hist.length < 2) return;
    future.push(hist.pop());
    restore(hist[hist.length - 1].state);
    dirty = hist.length > 1;
  }
  function redo() {
    if (!future.length) return;
    var h = future.pop();
    hist.push(h);
    restore(h.state);
    dirty = true;
  }
  function jump(i) {
    while (hist.length - 1 > i) future.push(hist.pop());
    restore(hist[hist.length - 1].state);
    dirty = hist.length > 1;
  }

  // ---------- Vẽ lại các bảng ----------
  function refresh() {
    root.querySelector('[data-act=undo]').disabled = hist.length < 2;
    root.querySelector('[data-act=redo]').disabled = !future.length;
    renderLayers(); renderSteps(); renderProps(); qc();
    $('foot-layers').textContent = 'Layer ' + layers().length;
  }
  function label(o) {
    if (o.name) return o.name;
    return { 'i-text': 'Chữ', textbox: 'Chữ', image: 'Ảnh', path: 'Nét tẩy' }[o.type] || 'Lớp';
  }
  function renderLayers() {
    var ol = $('layers'), act = canvas.getActiveObject();
    ol.innerHTML = '';
    layers().slice().reverse().forEach(function (o) {
      var li = document.createElement('li');
      if (o === act) li.className = 'on';
      var name = document.createElement('button');
      name.type = 'button'; name.className = 'link';
      name.textContent = label(o) + (o.type === 'i-text' ? ': ' + (o.text || '').slice(0, 24) : '');
      name.onclick = function () { canvas.setActiveObject(o); canvas.requestRenderAll(); refresh(); };
      li.appendChild(name);
      [['👁', o.visible ? 'Ẩn lớp' : 'Hiện lớp', function () { o.visible = !o.visible; commit(o.visible ? 'Hiện lớp' : 'Ẩn lớp'); canvas.requestRenderAll(); }],
       ['↑', 'Lên lớp', function () { canvas.bringForward(o); commit('Lên lớp'); }],
       ['↓', 'Xuống lớp', function () { if (canvas.getObjects().indexOf(o) > 1) { canvas.sendBackwards(o); commit('Xuống lớp'); } }],
       ['✕', 'Xóa lớp', function () { canvas.remove(o); commit('Xóa lớp'); }]
      ].forEach(function (b) {
        var x = document.createElement('button');
        x.type = 'button'; x.className = 'mini' + (b[0] === '👁' && !o.visible ? ' off' : '');
        x.textContent = b[0]; x.title = b[1]; x.onclick = b[2];
        li.appendChild(x);
      });
      ol.appendChild(li);
    });
    if (!ol.children.length) ol.innerHTML = '<li class="muted">Chưa có lớp nào.</li>';
  }
  function renderSteps() {
    var ol = $('steps');
    ol.innerHTML = '';
    hist.forEach(function (h, i) {
      var li = document.createElement('li');
      var b = document.createElement('button');
      b.type = 'button'; b.className = 'link'; b.textContent = h.label;
      if (i === hist.length - 1) li.className = 'on';
      b.onclick = function () { jump(i); };
      li.appendChild(b); ol.appendChild(li);
    });
    future.slice().reverse().forEach(function (h) {
      var li = document.createElement('li'); li.className = 'undone'; li.textContent = h.label; ol.appendChild(li);
    });
  }
  function renderProps() {
    var o = canvas.getActiveObject();
    var sel = o && o !== cropRect && !o.isPage;
    $('p-obj').hidden = !sel;
    $('p-doc').hidden = !!sel;
    if (sel) {
      $('o-name').textContent = 'Lớp đang chọn: ' + label(o);
      setVal('o-w', Math.round(o.getScaledWidth())); setVal('o-h', Math.round(o.getScaledHeight()));
      setVal('o-angle', Math.round(o.angle || 0)); setVal('o-opacity', Math.round((o.opacity == null ? 1 : o.opacity) * 100));
    }
    var isText = o && (o.type === 'i-text' || o.type === 'textbox');
    $('text-props').hidden = !isText;
    if (isText) {
      setVal('t-content', o.text); setVal('t-size', Math.round(o.fontSize * (o.scaleY || 1)));
      setVal('t-weight', String(o.fontWeight || 400)); setVal('t-fill', hex(o.fill, '#111111'));
      setVal('t-stroke', hex(o.stroke, '#ffffff')); setVal('t-stroke-w', o.strokeWidth && o.stroke ? Math.round(o.strokeWidth) : 0);
      $('t-bg-on').checked = !!o.backgroundColor; if (o.backgroundColor) setVal('t-bg', hex(o.backgroundColor, '#ffffff'));
      setVal('t-align', o.textAlign || 'left');
    }
    var img = mainImage();
    $('c-target').textContent = img ? 'Đang chỉnh: ' + label(img) : 'Chưa có lớp ảnh để chỉnh màu.';
    if (img) readFilters(img);
  }
  function setVal(id, v) { var el = $(id); if (document.activeElement !== el) el.value = v; }
  function hex(c, dflt) { return typeof c === 'string' && /^#[0-9a-f]{6}$/i.test(c) ? c : dflt; }

  // ---------- Máy kiểm (QC) ----------
  function qc() {
    var warns = [];
    if (Math.min(W, H) < cfg.minSide) warns.push('Khung nhỏ (' + W + '×' + H + '): cạnh ngắn dưới ' + cfg.minSide + ' px dễ mờ khi đăng.');
    layers().forEach(function (o) {
      if (!o.visible) return;
      var r = o.getBoundingRect(true, true);
      var isText = o.type === 'i-text' || o.type === 'textbox';
      if (isText && (r.left < -1 || r.top < -1 || r.left + r.width > W + 1 || r.top + r.height > H + 1))
        warns.push('Chữ "' + (o.text || '').slice(0, 20) + '" bị tràn ra ngoài khung.');
      if (isText && o.fontSize * (o.scaleY || 1) < Math.min(W, H) * 0.025)
        warns.push('Chữ "' + (o.text || '').slice(0, 20) + '" nhỏ, khó đọc trên điện thoại.');
      if (o.type === 'image' && (o.scaleX > 1.6 || o.scaleY > 1.6))
        warns.push(label(o) + ' bị phóng to quá ' + Math.round(Math.max(o.scaleX, o.scaleY) * 100) + '%, có thể mờ.');
    });
    var covered = layers().some(function (o) {
      if (!o.visible || o.type !== 'image' || (o.opacity || 1) < 1) return false;
      var r = o.getBoundingRect(true, true);
      return r.left <= 1 && r.top <= 1 && r.left + r.width >= W - 1 && r.top + r.height >= H - 1;
    });
    var anyImage = layers().some(function (o) { return o.type === 'image' && o.visible; });
    if (!anyImage) warns.push('Khung chưa có ảnh nào.');
    var list = $('qc-list');
    list.innerHTML = '';
    warns.forEach(function (w) { var li = document.createElement('li'); li.className = 'warn'; li.textContent = '! ' + w; list.appendChild(li); });
    var ok = document.createElement('li');
    ok.className = 'ok';
    ok.textContent = covered ? '✓ Ảnh phủ kín khung.' : '✓ Phần trống của khung sẽ là màu nền ' + bg + '.';
    list.appendChild(ok);
    var b = $('qc');
    b.className = 'qc ' + (warns.length ? 'warn' : 'ok');
    b.textContent = warns.length ? 'QC: ' + warns.length + ' lưu ý' : '✓ QC';
  }

  // ---------- Bảng công cụ ----------
  function openTool(name) {
    var next = tool === name && name !== 'crop' ? '' : name;
    if (tool === 'crop' && next !== 'crop') stopCrop(false);
    if (tool === 'erase' && next !== 'erase') drawing(false);
    tool = next;
    root.querySelectorAll('.ed-panel').forEach(function (p) { p.hidden = p.dataset.panel !== tool; });
    root.querySelectorAll('.ed-tools [data-tool], .ed-bar [data-tool]').forEach(function (b) { b.classList.toggle('on', b.dataset.tool === tool); });
    if (tool === 'crop') startCrop();
    if (tool === 'erase') drawing(true);
    if (tool === 'text' && !isText(canvas.getActiveObject())) {
      var t = layers().filter(isText);
      if (!t.length) addText();
    }
    refresh();
    if (tool) { var p = root.querySelector('.ed-panel[data-panel="' + tool + '"]'); if (p && window.innerWidth < 900) p.scrollIntoView({ behavior: 'smooth', block: 'nearest' }); }
  }
  function isText(o) { return o && (o.type === 'i-text' || o.type === 'textbox'); }
  function setMode(m) {
    mode = m;
    root.querySelectorAll('[data-mode]').forEach(function (b) { b.classList.toggle('on', b.dataset.mode === m); });
    canvas.selection = m === 'select';
    canvas.skipTargetFind = m === 'pan';
    canvas.defaultCursor = m === 'pan' ? 'grab' : 'default';
  }

  // Cắt ảnh: khung xanh trên trang, Cắt = đổi cỡ khung và dời mọi lớp (không làm phẳng, vẫn sửa từng lớp được)
  function startCrop() {
    if (cropRect) return;
    canvas.discardActiveObject();
    cropRect = new fabric.Rect({ left: W * 0.05, top: H * 0.05, width: W * 0.9, height: H * 0.9, fill: 'rgba(37,99,235,0.08)',
      stroke: '#2563eb', strokeWidth: 2 / zoom(), strokeDashArray: [8 / zoom(), 6 / zoom()], strokeUniform: true,
      lockRotation: true, excludeFromExport: true, objectCaching: false });
    cropRect.setControlsVisibility({ mtr: false });
    canvas.add(cropRect);
    setRatio(cropRatio);
    canvas.setActiveObject(cropRect);
    canvas.requestRenderAll();
  }
  function setRatio(r) {
    cropRatio = r;
    root.querySelectorAll('#crop-ratios .chip').forEach(function (c) { c.classList.toggle('on', Number(c.dataset.ratio || 0) === r); });
    if (!cropRect) return;
    var side = !r;
    cropRect.setControlsVisibility({ ml: side, mr: side, mt: side, mb: side, mtr: false });
    if (r) {
      var w = W * 0.9, h = w / r;
      if (h > H * 0.9) { h = H * 0.9; w = h * r; }
      cropRect.set({ width: w, height: h, scaleX: 1, scaleY: 1, left: (W - w) / 2, top: (H - h) / 2 });
      cropRect.setCoords();
    }
    canvas.requestRenderAll();
  }
  function stopCrop(apply) {
    if (!cropRect) return;
    var r = cropRect.getBoundingRect(true, true);
    canvas.remove(cropRect);
    cropRect = null;
    if (apply) {
      var x = Math.max(0, Math.round(r.left)), y = Math.max(0, Math.round(r.top));
      var w = Math.round(Math.min(W, r.left + r.width) - x), h = Math.round(Math.min(H, r.top + r.height) - y);
      if (w >= 20 && h >= 20) {
        layers().forEach(function (o) { o.set({ left: o.left - x, top: o.top - y }); o.setCoords(); });
        setDoc(w, h);
        commit('Cắt ảnh ' + w + '×' + h);
        fit();
      }
    }
    if (tool === 'crop') { tool = ''; openTool(''); }
  }

  // Đổi cỡ khung: các lớp giữ ở giữa
  function resizeDoc(w, h, labelText) {
    w = Math.round(w); h = Math.round(h);
    if (!(w >= 100 && h >= 100 && w <= 4000 && h <= 4000)) { flash('Khung mỗi cạnh từ 100 đến 4000 px.'); renderProps(); $('d-w').value = W; $('d-h').value = H; return; }
    var dx = (w - W) / 2, dy = (h - H) / 2;
    layers().forEach(function (o) { o.set({ left: o.left + dx, top: o.top + dy }); o.setCoords(); });
    setDoc(w, h);
    commit(labelText || 'Đổi khung ' + w + '×' + h);
    fit();
  }

  // Xoay / lật: lớp đang chọn, hoặc cả ảnh nếu không chọn gì
  function rotate() {
    var o = canvas.getActiveObject();
    if (o && o !== cropRect) { o.rotate(((o.angle || 0) + 90) % 360); o.setCoords(); commit('Xoay lớp 90°'); canvas.requestRenderAll(); return; }
    canvas.discardActiveObject();
    var nw = H, nh = W;
    layers().forEach(function (x) {
      var c = x.getCenterPoint();
      x.rotate(((x.angle || 0) + 90) % 360);
      x.setPositionByOrigin(new fabric.Point(H - c.y, c.x), 'center', 'center');
      x.setCoords();
    });
    setDoc(nw, nh);
    commit('Xoay ảnh 90°');
    fit();
  }
  function flip() {
    var o = canvas.getActiveObject();
    if (o && o !== cropRect) { o.set('flipX', !o.flipX); commit('Lật lớp'); canvas.requestRenderAll(); return; }
    canvas.discardActiveObject();
    layers().forEach(function (x) {
      var c = x.getCenterPoint();
      x.set({ flipX: !x.flipX, angle: -(x.angle || 0) });
      x.setPositionByOrigin(new fabric.Point(W - c.x, c.y), 'center', 'center');
      x.setCoords();
    });
    commit('Lật ảnh');
    canvas.requestRenderAll();
  }
  function place(o, how) {
    if (!o) return;
    if (how === 'contain' || how === 'cover') {
      var k = (how === 'contain' ? Math.min : Math.max)(W / o.width, H / o.height);
      o.set({ scaleX: k * (o.scaleX < 0 ? -1 : 1), scaleY: k, angle: 0 });
      how = 'center';
    }
    var c = o.getCenterPoint();
    var nx = how === 'center-v' ? c.x : W / 2, ny = how === 'center-h' ? c.y : H / 2;
    o.setPositionByOrigin(new fabric.Point(nx, ny), 'center', 'center');
    o.setCoords();
    canvas.requestRenderAll();
  }

  // Chữ
  function fontReady() {
    return document.fonts && document.fonts.load ? Promise.all([document.fonts.load('400 40px "Be Vietnam Pro"', 'Ấ'),
      document.fonts.load('700 40px "Be Vietnam Pro"', 'Ấ'), document.fonts.load('800 40px "Be Vietnam Pro"', 'Ấ')]).catch(function () {}) : Promise.resolve();
  }
  function addText() {
    fontReady().then(function () {
      var t = new fabric.IText('Nhập chữ', { fontFamily: FONT, fontWeight: 700, fontSize: Math.round(Math.min(W, H) * 0.08),
        fill: cfg.colors[0] || '#111111', textAlign: 'center', name: 'Chữ', strokeUniform: true, paintFirst: 'stroke' });
      canvas.add(t);
      place(t, 'center');
      canvas.setActiveObject(t);
      commit('Thêm chữ');
      $('t-content').focus(); $('t-content').select();
    });
  }
  function textSet(props, step) {
    var o = canvas.getActiveObject();
    if (!isText(o)) return;
    o.set(props);
    if (o.initDimensions) o.initDimensions();
    o.setCoords();
    canvas.requestRenderAll();
    if (step) commit(step); else renderLayers();
  }

  // Tẩy (tô màu nền lên chỗ cần xóa)
  function brush() {
    var b = canvas.freeDrawingBrush;
    b.width = Number($('e-size').value) / 1;
    b.color = $('e-bg').checked ? bg : $('e-color').value;
  }
  function drawing(on) {
    canvas.isDrawingMode = on;
    if (on) { canvas.freeDrawingBrush = new fabric.PencilBrush(canvas); brush(); canvas.discardActiveObject(); }
    canvas.requestRenderAll();
  }

  // Màu sắc (bộ lọc trên lớp ảnh)
  var F = fabric.Image.filters;
  function readFilters(img) {
    var get = function (T, key, k) { var f = (img.filters || []).find(function (x) { return x instanceof T; }); return f ? Math.round(f[key] * k) : 0; };
    setVal('c-bright', get(F.Brightness, 'brightness', 100));
    setVal('c-contrast', get(F.Contrast, 'contrast', 100));
    setVal('c-sat', get(F.Saturation, 'saturation', 100));
    $('c-gray').checked = (img.filters || []).some(function (x) { return x instanceof F.Grayscale; });
  }
  var pending = 0;
  function applyFilters(step) {
    var img = mainImage();
    if (!img) return;
    var b = Number($('c-bright').value) / 100, c = Number($('c-contrast').value) / 100, s = Number($('c-sat').value) / 100;
    var list = [];
    if (b) list.push(new F.Brightness({ brightness: b }));
    if (c) list.push(new F.Contrast({ contrast: c }));
    if (s) list.push(new F.Saturation({ saturation: s }));
    if ($('c-gray').checked) list.push(new F.Grayscale());
    img.filters = list;
    cancelAnimationFrame(pending);
    pending = requestAnimationFrame(function () { img.applyFilters(); canvas.requestRenderAll(); if (step) commit(step); });
  }

  // Thêm ảnh (ảnh từ máy, logo khách)
  function addImage(url, name, scale) {
    fabric.Image.fromURL(url, function (img) {
      if (!img || !img.width) { flash('Không mở được ảnh này.'); return; }
      var k = Math.min(1, (Math.min(W, H) * scale) / Math.max(img.width, img.height));
      img.set({ scaleX: k, scaleY: k, name: name });
      canvas.add(img);
      place(img, 'center');
      canvas.setActiveObject(img);
      commit('Thêm ' + name.toLowerCase());
    });
  }

  // ---------- AI sửa ảnh trên Z2 ----------
  function imageBlob(img) {
    var el = img._originalElement || img.getElement();
    var c = document.createElement('canvas');
    c.width = el.naturalWidth || el.width; c.height = el.naturalHeight || el.height;
    c.getContext('2d').drawImage(el, 0, 0);
    return new Promise(function (ok) { c.toBlob(function (b) {
      if (b && b.size > cfg.maxUpload * 0.9) c.toBlob(ok, 'image/jpeg', 0.92); else ok(b);
    }, 'image/png'); });
  }
  function busy(text) {
    var el = $('ed-busy');
    el.hidden = !text;
    el.querySelector('b').textContent = text || '';
    root.querySelectorAll('[data-ai], [data-save]').forEach(function (b) { b.disabled = !!text; });
  }
  function ai(kind) {
    var img = mainImage();
    if (!img) { flash('Chưa có lớp ảnh để AI sửa.'); return; }
    busy(kind === 'tach-nen' ? 'Máy Z2 đang tách nền (lần đầu có thể mất 30–60 giây)…' : 'Máy Z2 đang làm đẹp ảnh…');
    imageBlob(img).then(function (blob) {
      var fd = new FormData();
      fd.append('csrf', cfg.csrf); fd.append('image', blob, 'lop.png');
      return fetch('/sua-anh/ai/' + kind, { method: 'POST', body: fd, credentials: 'same-origin' });
    }).then(function (r) {
      if (!r.ok) return r.json().catch(function () { return {}; }).then(function (j) { throw new Error(j.error || 'Máy chủ báo lỗi ' + r.status); });
      return r.blob();
    }).then(function (blob) {
      var el = new Image();
      el.onload = function () {
        img.setElement(el);
        if (img.filters && img.filters.length) img.applyFilters();
        img.setCoords();
        canvas.requestRenderAll();
        commit(kind === 'tach-nen' ? 'AI tách nền' : 'AI làm đẹp');
        busy('');
      };
      el.onerror = function () { busy(''); flash('Ảnh AI trả về bị lỗi.'); };
      el.src = URL.createObjectURL(blob);
    }).catch(function (e) { busy(''); flash(e.message); });
  }

  // ---------- Lưu bản mới ----------
  function exportBlob() {
    var vpt = canvas.viewportTransform.slice(), act = canvas.getActiveObject();
    canvas.discardActiveObject();
    if (cropRect) cropRect.visible = false;
    canvas.setViewportTransform([1, 0, 0, 1, 0, 0]);
    var el = canvas.toCanvasElement(1, { left: 0, top: 0, width: W, height: H });
    canvas.setViewportTransform(vpt);
    if (cropRect) cropRect.visible = true;
    if (act) canvas.setActiveObject(act);
    canvas.requestRenderAll();
    return new Promise(function (ok) { el.toBlob(ok, 'image/jpeg', 0.92); });
  }
  function save(how) {
    if (saving) return;
    if (cropRect) stopCrop(true);
    if (canvas.isDrawingMode) drawing(false);
    saving = true;
    busy('Đang lưu bản mới…');
    var steps = hist.slice(1).map(function (h) { return h.label; });
    var note = steps.length ? Array.from(new Set(steps)).join(', ') : 'Lưu lại không đổi';
    exportBlob().then(function (blob) {
      var fd = new FormData();
      fd.append('csrf', cfg.csrf); fd.append('image', blob, 'anh-da-sua.jpg');
      fd.append('note', note.slice(0, 300)); fd.append('mode', how); fd.append('phieu', cfg.phieu);
      return fetch(cfg.save, { method: 'POST', body: fd, credentials: 'same-origin' });
    }).then(function (r) {
      return r.json().catch(function () { return { error: 'Máy chủ báo lỗi ' + r.status }; });
    }).then(function (j) {
      if (j.error || !j.url) throw new Error(j.error || 'Lưu không được.');
      dirty = false;
      location.href = j.url;
    }).catch(function (e) { saving = false; busy(''); flash(e.message); });
  }

  function flash(msg) {
    var el = $('ed-error');
    el.textContent = msg; el.hidden = false;
    clearTimeout(flash.t); flash.t = setTimeout(function () { el.hidden = true; }, 8000);
  }

  // ---------- Gắn sự kiện ----------
  root.addEventListener('click', function (e) {
    var b = e.target.closest('button');
    if (!b || !root.contains(b)) return;
    if (b.dataset.mode) setMode(b.dataset.mode);
    if (b.dataset.tool) openTool(b.dataset.tool);
    if (b.dataset.save) save(b.dataset.save);
    if (b.dataset.ai) ai(b.dataset.ai);
    if (b.dataset.ratio !== undefined) setRatio(Number(b.dataset.ratio || 0));
    var a = b.dataset.act, o = canvas.getActiveObject();
    if (!a) return;
    if (a === 'zin') zoomBy(1.25);
    else if (a === 'zout') zoomBy(0.8);
    else if (a === 'fit') fit();
    else if (a === 'rotate') rotate();
    else if (a === 'flip') flip();
    else if (a === 'undo') undo();
    else if (a === 'redo') redo();
    else if (o && o !== cropRect) {
      if (a === 'center') { place(o, 'center'); commit('Căn giữa'); }
      else if (a === 'center-h' || a === 'center-v') { place(o, a); commit('Căn giữa'); }
      else if (a === 'contain') { place(o, 'contain'); commit('Vừa khung'); }
      else if (a === 'cover') { place(o, 'cover'); commit('Phủ kín khung'); }
      else if (a === 'up') { canvas.bringForward(o); commit('Lên lớp'); }
      else if (a === 'down') { if (canvas.getObjects().indexOf(o) > 1) { canvas.sendBackwards(o); commit('Xuống lớp'); } }
      else if (a === 'delete') { canvas.remove(o); canvas.discardActiveObject(); commit('Xóa lớp'); }
      else if (a === 'dup') o.clone(function (c) { c.set({ left: o.left + 20, top: o.top + 20, name: o.name }); canvas.add(c); canvas.setActiveObject(c); commit('Nhân bản lớp'); }, PROPS);
    } else if (a === 'center') flash('Chọn một lớp trên ảnh trước rồi bấm căn giữa.');
  });
  $('crop-apply').onclick = function () { stopCrop(true); };
  $('crop-cancel').onclick = function () { stopCrop(false); };
  $('text-add').onclick = addText;
  $('e-done').onclick = function () { openTool('erase'); };
  ['e-size', 'e-color', 'e-bg'].forEach(function (id) { $(id).addEventListener('input', function () { if (canvas.isDrawingMode) brush(); }); });

  $('t-content').addEventListener('input', function () {
    textSet({ text: this.value });
    var o = canvas.getActiveObject(); // chữ dài quá khung thì tự thu nhỏ cho vừa
    if (!isText(o)) return;
    if (o.getScaledWidth() > W * 0.92) o.scale(W * 0.92 / o.width);
    o.setCoords();
    var r = o.getBoundingRect(true, true);
    if (r.left < 0 || r.left + r.width > W) place(o, 'center-h');
    renderProps(); qc();
  });
  $('t-content').addEventListener('change', function () { commit('Sửa chữ'); });
  $('t-size').addEventListener('change', function () { var o = canvas.getActiveObject(); if (isText(o)) textSet({ fontSize: Math.max(8, Number(this.value) / (o.scaleY || 1)) }, 'Cỡ chữ'); });
  $('t-weight').addEventListener('change', function () { textSet({ fontWeight: Number(this.value) }, 'Độ đậm chữ'); });
  $('t-fill').addEventListener('input', function () { textSet({ fill: this.value }); });
  $('t-fill').addEventListener('change', function () { commit('Màu chữ'); });
  $('t-stroke').addEventListener('change', function () { textSet({ stroke: this.value, strokeWidth: Number($('t-stroke-w').value) || 0 }, 'Viền chữ'); });
  $('t-stroke-w').addEventListener('change', function () { var w = Number(this.value) || 0; textSet({ stroke: w ? $('t-stroke').value : null, strokeWidth: w }, 'Viền chữ'); });
  $('t-bg-on').addEventListener('change', function () { textSet({ backgroundColor: this.checked ? $('t-bg').value : '' }, 'Nền chữ'); });
  $('t-bg').addEventListener('change', function () { $('t-bg-on').checked = true; textSet({ backgroundColor: this.value }, 'Nền chữ'); });
  $('t-align').addEventListener('change', function () { textSet({ textAlign: this.value }, 'Căn chữ'); });

  ['c-bright', 'c-contrast', 'c-sat'].forEach(function (id) {
    $(id).addEventListener('input', function () { applyFilters(); });
    $(id).addEventListener('change', function () { applyFilters('Chỉnh màu'); });
  });
  $('c-gray').addEventListener('change', function () { applyFilters(this.checked ? 'Trắng đen' : 'Bỏ trắng đen'); });
  $('c-reset').onclick = function () { ['c-bright', 'c-contrast', 'c-sat'].forEach(function (id) { $(id).value = 0; }); $('c-gray').checked = false; applyFilters('Đặt lại màu'); };

  $('add-image').addEventListener('change', function () {
    var f = this.files && this.files[0];
    if (f) addImage(URL.createObjectURL(f), 'Ảnh thêm', 0.6);
    this.value = '';
  });
  if ($('add-logo')) $('add-logo').onclick = function () { addImage(cfg.logo, 'Logo', 0.22); };

  $('d-w').addEventListener('change', function () { resizeDoc(Number(this.value), H); });
  $('d-h').addEventListener('change', function () { resizeDoc(W, Number(this.value)); });
  $('d-size').addEventListener('change', function () {
    var v = this.value.split('x'); this.value = '';
    if (v.length !== 2) return;
    var w = Number(v[0]), h = Number(v[1]);
    resizeDoc(w, h, 'Đổi khung ' + w + '×' + h);
    var img = mainImage(); if (img) { place(img, 'cover'); commit('Ảnh phủ kín khung'); }
  });
  $('d-bg').addEventListener('input', function () { setDoc(W, H, this.value); if (canvas.isDrawingMode) brush(); });
  $('d-bg').addEventListener('change', function () { commit('Màu nền'); });
  $('z-pct').addEventListener('change', function () { zoomBy((Number(this.value) || 100) / 100 / zoom()); });

  function objNum(id, fn, step) {
    $(id).addEventListener('change', function () {
      var o = canvas.getActiveObject(), v = Number(this.value);
      if (!o || o === cropRect || isNaN(v)) return;
      fn(o, v); o.setCoords(); canvas.requestRenderAll(); commit(step);
    });
  }
  objNum('o-w', function (o, v) { if (v > 0) { o.setCoords(); o.scaleToWidth(v); } }, 'Đổi cỡ lớp');
  objNum('o-h', function (o, v) { if (v > 0) { o.setCoords(); o.scaleToHeight(v); } }, 'Đổi cỡ lớp');
  objNum('o-angle', function (o, v) { o.rotate(v); }, 'Xoay lớp');
  objNum('o-opacity', function (o, v) { o.set('opacity', Math.max(0.05, Math.min(1, v / 100))); }, 'Độ rõ lớp');

  // Bảng màu nhanh: màu thương hiệu + trắng, đen
  root.querySelectorAll('.swatches').forEach(function (box) {
    cfg.colors.concat(['#ffffff', '#111111']).forEach(function (c) {
      var b = document.createElement('button');
      b.type = 'button'; b.className = 'swatch'; b.style.background = c; b.title = c;
      b.onclick = function () { var t = $(box.dataset.target); t.value = c; t.dispatchEvent(new Event('input')); t.dispatchEvent(new Event('change')); };
      box.appendChild(b);
    });
  });

  canvas.on('selection:created', refresh);
  canvas.on('selection:updated', refresh);
  canvas.on('selection:cleared', refresh);
  canvas.on('object:modified', function (e) {
    if (e.target === cropRect) return;
    commit(isText(e.target) ? 'Di chuyển chữ' : 'Di chuyển / đổi cỡ');
  });
  canvas.on('object:scaling', function (e) { if (e.target !== cropRect) renderProps(); });
  canvas.on('text:editing:exited', function () { commit('Sửa chữ'); });
  canvas.on('text:changed', function () { renderProps(); });
  canvas.on('path:created', function (e) { e.path.set({ name: 'Nét tẩy' }); commit('Tẩy'); });

  // Kéo khung nhìn: công cụ bàn tay, hoặc giữ phím cách; lăn chuột + Ctrl để phóng to
  var panning = false, last = null, space = false;
  canvas.on('mouse:down', function (o) {
    if (mode === 'pan' || space) { panning = true; last = { x: o.e.clientX, y: o.e.clientY }; canvas.setCursor('grabbing'); }
  });
  canvas.on('mouse:move', function (o) {
    if (!panning) return;
    var v = canvas.viewportTransform;
    v[4] += o.e.clientX - last.x; v[5] += o.e.clientY - last.y;
    last = { x: o.e.clientX, y: o.e.clientY };
    canvas.setViewportTransform(v);
  });
  canvas.on('mouse:up', function () { panning = false; });
  canvas.on('mouse:wheel', function (o) {
    var e = o.e;
    if (e.ctrlKey || e.metaKey) zoomBy(e.deltaY > 0 ? 0.9 : 1.1, new fabric.Point(e.offsetX, e.offsetY));
    else { var v = canvas.viewportTransform; v[4] -= e.deltaX; v[5] -= e.deltaY; canvas.setViewportTransform(v); }
    e.preventDefault(); e.stopPropagation();
  });

  document.addEventListener('keydown', function (e) {
    var t = e.target, typing = t.tagName === 'INPUT' || t.tagName === 'TEXTAREA' || t.tagName === 'SELECT' || (canvas.getActiveObject() && canvas.getActiveObject().isEditing);
    if (typing) return;
    var k = e.key.toLowerCase();
    if ((e.ctrlKey || e.metaKey) && k === 'z') { e.preventDefault(); e.shiftKey ? redo() : undo(); }
    else if ((e.ctrlKey || e.metaKey) && k === 'y') { e.preventDefault(); redo(); }
    else if ((k === 'delete' || k === 'backspace') && canvas.getActiveObject() && canvas.getActiveObject() !== cropRect) {
      e.preventDefault(); canvas.remove(canvas.getActiveObject()); canvas.discardActiveObject(); commit('Xóa lớp');
    } else if (k === ' ' && !space) { space = true; canvas.skipTargetFind = true; canvas.defaultCursor = 'grab'; e.preventDefault(); }
    else if (k === 'v' && !e.ctrlKey && !e.metaKey) setMode('select');
    else if (k === 'c' && !e.ctrlKey && !e.metaKey) openTool('crop');
    else if (k === 'enter' && cropRect) stopCrop(true);
    else if (k === 'escape' && cropRect) stopCrop(false);
  });
  document.addEventListener('keyup', function (e) { if (e.key === ' ') { space = false; setMode(mode); } });

  // Giữ nút "Ảnh gốc" để so với ảnh lúc mở
  var cmp = $('ed-compare'), hold = $('hold-original');
  var show = function (on) { return function (e) { e.preventDefault(); cmp.hidden = !on; }; };
  hold.addEventListener('mousedown', show(true)); hold.addEventListener('touchstart', show(true));
  ['mouseup', 'mouseleave', 'touchend', 'touchcancel'].forEach(function (ev) { hold.addEventListener(ev, show(false)); });

  window.addEventListener('resize', function () { var v = canvas.viewportTransform.slice(); resize(); canvas.setViewportTransform(v); showDims(); });
  window.addEventListener('beforeunload', function (e) { if (dirty && !saving) { e.preventDefault(); e.returnValue = ''; } });

  // ---------- Mở ảnh ----------
  resize();
  fabric.Image.fromURL(cfg.src, function (img) {
    if (!img || !img.width) { $('ed-dims').textContent = 'Không mở được ảnh.'; return; }
    restoring = true;
    setDoc(img.width, img.height, '#ffffff');
    img.set({ left: 0, top: 0, name: 'Ảnh gốc' });
    canvas.add(img);
    restoring = false;
    fit();
    commit('Mở ảnh');
    dirty = false;
    root.classList.add('ready');
  });
  fontReady();
})();
