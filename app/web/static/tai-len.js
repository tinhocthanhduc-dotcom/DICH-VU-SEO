/* Tải ảnh, video chụp thật: dùng chung cho trang app và cổng tải lên cửa hàng (_upload_kit.jinja).
   Mỗi file gửi thành nhiều phần (data-chunk), lỗi mạng thì gửi lại đúng phần hỏng. Xong cả đợt thì danh sách
   tự gọn lại thành một dòng "Đã tải xong", sẵn sàng chọn đợt mới (thẻ đã chọn được giữ). */
(function () {
  var form = document.getElementById('up');
  if (!form) return;
  var CHUNK = +form.dataset.chunk, PHOTO_MAX = +form.dataset.photoMax, VIDEO_MAX = +form.dataset.videoMax;
  var ENDPOINT = form.dataset.endpoint, LIB = form.dataset.lib || '', DONE = form.dataset.done || '';
  var make = form.make_product, makeBox = document.getElementById('up-make'), batch = '';
  var posts = form.update_posts, postIds = [], postsBatch = false;
  var input = document.getElementById('up-files'), list = document.getElementById('up-list');
  var bar = document.getElementById('up-bar'), go = document.getElementById('up-go'), count = document.getElementById('up-count'), sub = document.getElementById('up-sub');
  var total = form.querySelector('.up-total'), totalBar = total.querySelector('span'), done = document.getElementById('up-done');
  var chips = Array.prototype.slice.call(form.querySelectorAll('.up-chip'));
  var items = [], busy = false, KEY = 'tai-nhanh-the', batches = [];

  function $(el, sel) { return el.querySelector(sel); }
  function esc(s) { var d = document.createElement('div'); d.textContent = s; return d.innerHTML; }
  function mb(n) { return n < 1048576 ? Math.max(1, Math.round(n / 1024)) + ' KB' : (n / 1048576).toFixed(n < 10485760 ? 1 : 0) + ' MB'; }
  function hex32() {
    var a = new Uint8Array(16), c = window.crypto || window.msCrypto;
    if (c && c.getRandomValues) c.getRandomValues(a); else for (var i = 0; i < 16; i++) a[i] = Math.floor(Math.random() * 256);
    return Array.prototype.map.call(a, function (b) { return ('0' + b.toString(16)).slice(-2); }).join('');
  }
  function isVideo(f) { return /^video\//.test(f.type) || /\.(mp4|mov|m4v|3gp|webm|mkv)$/i.test(f.name); }

  /* ---- Thẻ ---- */
  function setChip(c, on) { c.classList.toggle('on', on); c.setAttribute('aria-pressed', on ? 'true' : 'false'); }
  function showPicked() {
    Array.prototype.forEach.call(form.querySelectorAll('.up-group'), function (g) {
      var on = Array.prototype.slice.call(g.querySelectorAll('.up-chip.on')).map(function (c) { return c.dataset.tag; });
      var p = $(g, '.up-picked');
      p.textContent = on.length ? on.join(', ') : p.dataset.empty;
      p.classList.toggle('has', on.length > 0);
    });
  }
  function tags() {
    var out = chips.filter(function (c) { return c.classList.contains('on'); }).map(function (c) { return c.dataset.tag; });
    var p = form.product.value.trim(); if (p) out.push(p);
    return out;
  }
  /* ---- Tạo trang sản phẩm: chỉ khi Cảnh gì có "Sản phẩm"; tick thì ô model bắt buộc ---- */
  function scene() { return chips.some(function (c) { return c.dataset.tag === 'Sản phẩm' && c.classList.contains('on'); }); }
  function makeOn() { return !!(make && DONE && scene() && make.checked); }
  function showMake() {
    if (!makeBox) return;
    makeBox.hidden = !scene();
    var opt = form.querySelector('.up-opt');
    if (opt) opt.textContent = makeOn() ? '(bắt buộc: model hoặc mã TD)' : '(không bắt buộc)';
    form.product.required = makeOn();
  }
  if (make) make.addEventListener('change', showMake);
  /* ---- Cập nhật ảnh mô tả cho bài viết: mọi cảnh, gom mã ảnh đã tải xong của đợt ---- */
  function postsOn() { return !!(posts && DONE && posts.checked); }

  /* ---- Gợi ý mã hàng ngay dưới ô (bàn phím iPhone cắt chữ gợi ý datalist): gõ không dấu, bấm là chọn ---- */
  var pick = form.product, box = document.getElementById('up-suggest'), PRODUCTS = [];
  try { PRODUCTS = JSON.parse((document.getElementById('up-products-data') || {}).textContent || '[]') || []; } catch (e) {}
  function fold(s) {
    return String(s || '').toLowerCase().normalize('NFD').replace(/[\u0300-\u036f]/g, '').replace(/đ/g, 'd');
  }
  function flat(s) { return fold(s).replace(/[^a-z0-9]/g, ''); }
  PRODUCTS.forEach(function (p) { p.f = fold(p.c + ' ' + p.n + ' ' + p.m); p.x = flat(p.c + ' ' + p.n + ' ' + p.m); p.k = flat(p.c); });
  var shown = [], cur = -1;
  function suggest() {
    if (!box) return;
    var q = fold(pick.value).trim(), words = q.split(/[\s,\/]+/).filter(Boolean);
    if (!q || !PRODUCTS.length) { close(); return; }
    var qf = flat(q);
    shown = PRODUCTS.filter(function (p) {
      return words.every(function (w) { var wf = flat(w); return p.f.indexOf(w) >= 0 || (wf && p.x.indexOf(wf) >= 0); });
    }).map(function (p) {
      var s = (p.k && p.k === qf ? 0 : p.k && p.k.indexOf(qf) === 0 ? 1 : p.c ? 2 : 3);
      return [s, p];
    }).sort(function (a, b) { return a[0] - b[0] || (a[1].c || '~').localeCompare(b[1].c || '~'); })
      .slice(0, 8).map(function (a) { return a[1]; });
    cur = -1;
    box.innerHTML = shown.length ? shown.map(function (p, i) {
      return '<li role="option" data-i="' + i + '">' + (p.c ? '<span class="up-code">' + esc(p.c) + '</span>' : '') +
        '<span class="up-name">' + esc(p.n || p.m) + '</span></li>';
    }).join('') : '<li class="up-none">Không thấy mã nào. Vẫn tải được: máy khớp theo chữ đã gõ, không chắc thì nhắn Zalo hỏi.</li>';
    box.hidden = false; pick.setAttribute('aria-expanded', 'true');
  }
  function close() { if (box) { box.hidden = true; box.innerHTML = ''; } shown = []; cur = -1; pick.setAttribute('aria-expanded', 'false'); }
  function choose(i) {
    var p = shown[i]; if (!p) return;
    pick.value = (p.c ? p.c + ' · ' : '') + (p.n || p.m);
    pick.value = pick.value.slice(0, 200);
    close(); remember();
  }
  if (box) {
    pick.addEventListener('input', suggest);
    pick.addEventListener('focus', function () { if (pick.value.trim()) suggest(); });
    pick.addEventListener('blur', function () { setTimeout(close, 150); });
    pick.addEventListener('keydown', function (e) {
      if (box.hidden || !shown.length) return;
      if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
        e.preventDefault(); cur = (cur + (e.key === 'ArrowDown' ? 1 : shown.length - 1)) % shown.length;
        Array.prototype.forEach.call(box.children, function (li, i) { li.classList.toggle('on', i === cur); });
      } else if (e.key === 'Enter' && cur >= 0) { e.preventDefault(); choose(cur); }
      else if (e.key === 'Escape') close();
    });
    /* pointerdown (trước blur) để bấm trên iPhone không bị đóng danh sách trước */
    box.addEventListener('pointerdown', function (e) {
      var li = e.target.closest && e.target.closest('li[data-i]'); if (!li) return;
      e.preventDefault(); choose(+li.dataset.i);
    });
  }
  function remember() { try { localStorage.setItem(KEY, JSON.stringify(tags())); } catch (e) {} }
  try { (JSON.parse(localStorage.getItem(KEY) || '[]') || []).forEach(function (t) {
    chips.forEach(function (c) { if (c.dataset.tag === t) setChip(c, true); }); }); } catch (e) {}
  chips.forEach(function (c) { c.addEventListener('click', function () { setChip(c, !c.classList.contains('on')); showPicked(); showMake(); remember(); }); });
  showPicked(); showMake();

  /* ---- Danh sách file ---- */
  function waiting() { return items.filter(function (it) { return it.state === 'wait' || it.state === 'err'; }); }
  function refresh() {
    var wait = waiting(), ok = items.filter(function (it) { return it.state === 'done'; }).length;
    var errs = items.filter(function (it) { return it.state === 'err'; }).length;
    var bytes = wait.reduce(function (s, it) { return s + it.file.size; }, 0);
    bar.hidden = !busy && !wait.length;
    go.disabled = busy || !wait.length;
    if (busy) {
      var all = items.filter(function (it) { return it.state !== 'skip'; });
      var sent = all.reduce(function (s, it) { return s + (it.sent || 0); }, 0), size = all.reduce(function (s, it) { return s + it.file.size; }, 0);
      go.textContent = 'Đang tải…';
      count.textContent = 'Đang tải ' + Math.min(ok + 1, all.length) + '/' + all.length + ' file';
      sub.textContent = mb(sent) + ' / ' + mb(size);
      total.hidden = false; totalBar.style.width = (size ? Math.round(100 * sent / size) : 0) + '%';
      return;
    }
    total.hidden = true;
    go.textContent = errs ? '↻ Thử lại ' + wait.length + ' file' : '⬆ Tải lên' + (wait.length ? ' ' + wait.length + ' file' : '');
    count.textContent = wait.length ? wait.length + ' file chờ tải' : 'Chưa chọn file nào';
    sub.textContent = wait.length ? mb(bytes) + (errs ? ' · ' + errs + ' file lỗi' : '') : '';
  }
  function setProgress(it, frac) { $(it.li, '.up-prog > span').style.width = Math.round(100 * frac) + '%'; }
  function setMsg(it, text, cls) { var m = $(it.li, '.up-msg'); m.textContent = text; m.className = 'up-msg' + (cls ? ' ' + cls : ''); }

  input.addEventListener('change', function () {
    Array.prototype.forEach.call(input.files, function (f) {
      var video = isVideo(f), li = document.createElement('li');
      var it = { file: f, video: video, id: hex32(), state: 'wait', li: li, sent: 0 };
      li.className = 'up-item';
      li.innerHTML = '<div class="up-thumb">' + (video ? '<span>▶</span>' : '<span>🖼</span>') + '</div>' +
        '<div class="up-info"><div class="up-name">' + esc(f.name) + '</div>' +
        '<div class="up-meta">' + (video ? 'Video' : 'Ảnh') + ' · ' + mb(f.size) + ' <button type="button" class="up-note-btn">✎ Ghi chú</button></div>' +
        '<input class="up-note" maxlength="500" placeholder="Mô tả riêng file này" hidden>' +
        '<div class="up-prog"><span></span></div><div class="up-msg"></div></div>' +
        '<button type="button" class="up-x" aria-label="Bỏ file này">✕</button>';
      if (!video && /^image\/(jpeg|png|webp|gif)$/.test(f.type) && window.URL) {
        var img = document.createElement('img'); img.alt = ''; img.src = URL.createObjectURL(f);
        img.onload = function () { URL.revokeObjectURL(img.src); };
        $(li, '.up-thumb').innerHTML = ''; $(li, '.up-thumb').appendChild(img);
      }
      var max = video ? VIDEO_MAX : PHOTO_MAX;
      if (f.size > max) { it.state = 'skip'; li.classList.add('bad'); setMsg(it, 'Quá lớn (tối đa ' + mb(max) + '), bỏ qua.', 'error'); }
      $(li, '.up-note-btn').addEventListener('click', function () {
        var n = $(li, '.up-note'); n.hidden = !n.hidden; if (!n.hidden) n.focus();
      });
      $(li, '.up-x').addEventListener('click', function () {
        if (it.state === 'up') return;
        items.splice(items.indexOf(it), 1); li.remove(); refresh();
      });
      items.push(it); list.appendChild(li);
    });
    input.value = ''; refresh();
    if (!bar.hidden && bar.scrollIntoView) bar.scrollIntoView({ behavior: 'smooth', block: 'end' });
  });

  /* ---- Gửi từng phần ---- */
  function send(it, index, parts, tries) {
    var f = it.file, fd = new FormData();
    fd.append('csrf', form.csrf.value);
    if (form.client_id) fd.append('client_id', form.client_id.value);
    fd.append('upload_id', it.id); fd.append('index', index); fd.append('total', parts); fd.append('size', f.size);
    fd.append('name', f.name); fd.append('mime', f.type || '');
    fd.append('title', form.title.value); fd.append('description', $(it.li, '.up-note').value);
    fd.append('tags', tags().join(', '));
    if (makeOn()) { fd.append('intake', batch); fd.append('product', form.product.value.trim()); }
    fd.append('chunk', f.slice(index * CHUNK, Math.min(f.size, (index + 1) * CHUNK)), 'phan');
    return fetch(ENDPOINT, { method: 'POST', body: fd, credentials: 'same-origin' })
      .then(function (r) { return r.json().catch(function () { return { loi: 'Máy chủ trả lỗi ' + r.status }; }).then(function (j) { j._http = r.status; return j; }); })
      .catch(function () { return { loi: 'Mất kết nối mạng', _net: true }; })
      .then(function (j) {
        if (j.loi && (j._net || j._http >= 500) && tries < 4) {
          setMsg(it, 'Mạng chập chờn, thử lại phần ' + (index + 1) + '…');
          return new Promise(function (ok) { setTimeout(ok, 2000 * (tries + 1)); }).then(function () { return send(it, index, parts, tries + 1); });
        }
        return j;
      });
  }
  function upload(it) {
    var parts = Math.max(1, Math.ceil(it.file.size / CHUNK));
    it.state = 'up'; it.sent = 0; it.li.classList.remove('bad'); it.li.classList.add('busy'); setMsg(it, 'Đang tải…');
    function step(i) {
      return send(it, i, parts, 0).then(function (j) {
        if (j.loi) throw new Error(j.loi);
        it.sent = Math.min(it.file.size, (i + 1) * CHUNK); setProgress(it, it.sent / it.file.size); refresh();
        if (!j.done) return step(j.next);
        it.state = 'done'; it.kind = j.kind; it.li.classList.remove('busy'); it.li.classList.add('ok');
        if (postsBatch && j.kind !== 'VID' && j.asset_id) postIds.push(j.asset_id);
        setMsg(it, j.kind === 'VID' ? 'Xong, máy chủ đang nén video' : 'Xong', 'ok');
      });
    }
    return step(0).catch(function (e) {
      it.state = 'err'; it.sent = 0; it.id = hex32(); it.li.classList.remove('busy'); it.li.classList.add('bad');
      setProgress(it, 0); setMsg(it, 'Lỗi: ' + e.message, 'error');
    });
  }

  /* ---- Xong một đợt: gọn lại, sẵn sàng đợt mới ---- */
  function productDone() {
    var withPosts = postsBatch && postIds.length > 0;
    if (!batch && !withPosts) return Promise.resolve(null);
    var fd = new FormData();
    fd.append('csrf', form.csrf.value);
    if (form.client_id) fd.append('client_id', form.client_id.value);
    if (batch) fd.append('intake', batch);
    if (withPosts) { fd.append('posts', '1'); fd.append('asset_ids', postIds.join(',')); }
    fd.append('product', form.product.value.trim()); fd.append('title', form.title.value);
    return fetch(DONE, { method: 'POST', body: fd, credentials: 'same-origin' })
      .then(function (r) { return r.json(); })
      .then(function (j) {
        if (!j.loi) return j;
        return batch ? { tin: 'Chưa tạo được phiếu sản phẩm: ' + j.loi } : { tin_bai: 'Chưa cập nhật được bài: ' + j.loi };
      })
      .catch(function () {
        return { tin: batch ? 'Mất kết nối khi báo xong đợt. Máy sẽ tự khớp mã sau 30 phút.' : '',
                 tin_bai: withPosts ? 'Mất kết nối khi báo xong đợt nên chưa cập nhật bài. Ảnh đã vào Thư viện.' : '' };
      });
  }
  function finishBatch(product) {
    var ok = items.filter(function (it) { return it.state === 'done'; });
    if (!ok.length) return;
    var photos = ok.filter(function (it) { return it.kind !== 'VID'; }).length, videos = ok.length - photos;
    var now = new Date(), hh = ('0' + now.getHours()).slice(-2) + ':' + ('0' + now.getMinutes()).slice(-2);
    batches.unshift({ at: hh, photos: photos, videos: videos });
    ok.forEach(function (it) { it.li.remove(); });
    items = items.filter(function (it) { return it.state !== 'done'; });
    if (!items.some(function (it) { return it.state === 'err'; })) {
      form.title.value = '';
      items.filter(function (it) { return it.state === 'skip'; }).forEach(function (it) { it.li.remove(); });
      items = items.filter(function (it) { return it.state !== 'skip'; });
    }
    var parts = [];
    if (photos) parts.push(photos + ' ảnh');
    if (videos) parts.push(videos + ' video');
    var where = LIB ? ' <a href="' + LIB + '">Xem trong Thư viện</a>' : ' Xem lại trong app ở Thư viện.';
    done.innerHTML = '<div class="up-done-head"><span class="up-done-tick">✓</span><div><b>Đã tải xong ' + parts.join(', ') + '</b>' +
      '<small>' + (videos ? 'Video đang được máy chủ nén, vài phút sau xem được.' : 'Chọn tiếp đợt mới ở trên.') + where + '</small>' +
      (product && product.tin ? '<div class="up-product-done"><b>Sản phẩm:</b> ' + esc(product.tin) + '</div>' : '') +
      (product && product.tin_bai ? '<div class="up-product-done"><b>Bài viết:</b> ' + esc(product.tin_bai) + '</div>' : '') + '</div></div>' +
      '<details><summary>Các đợt đã tải lúc này (' + batches.length + ')</summary><ul>' + batches.map(function (h) {
        return '<li><b>' + h.at + '</b> · ' + (h.photos ? h.photos + ' ảnh' : '') + (h.photos && h.videos ? ', ' : '') + (h.videos ? h.videos + ' video' : '') + '</li>';
      }).join('') + '</ul></details>';
    done.hidden = false;
  }

  function oops(e) {
    busy = false; refresh();
    sub.textContent = 'Lỗi trang: ' + (e && e.message ? e.message : e) + '. Tải lại trang rồi thử lại.';
  }
  go.addEventListener('click', function () {
    if (busy) return;
    try {
      var todo = waiting();
      if (!todo.length) return;
      if (makeOn() && !form.product.value.trim()) {
        sub.textContent = 'Đã tick "Tạo trang sản phẩm trên web": gõ model hoặc mã TD trước khi tải lên.';
        form.product.focus(); return;
      }
      if (!items.some(function (it) { return it.state === 'err'; })) { batch = makeOn() ? hex32() : ''; postIds = []; }
      postsBatch = postsOn();
      busy = true; remember(); done.hidden = true; refresh();
      todo.reduce(function (p, it) { return p.then(function () { return upload(it); }); }, Promise.resolve())
        .then(function () {
          var pending = items.some(function (it) { return it.state === 'err'; });
          return (pending ? Promise.resolve(null) : productDone()).then(function (product) {
            busy = false; if (!pending) { batch = ''; postIds = []; } finishBatch(product); refresh();
          });
        })
        .catch(oops);
    } catch (e) { oops(e); }
  });
  window.addEventListener('beforeunload', function (e) { if (busy) { e.preventDefault(); e.returnValue = ''; } });
  refresh();
})();
