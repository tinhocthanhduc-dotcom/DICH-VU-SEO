/* Giao diện chung (17/11/2026): thông báo "Đã lưu" sau khi bấm nút gửi form, đóng menu khi bấm ra ngoài.
   Không đổi cách app xử lý: chỉ đọc nút vừa bấm và trang hiện ra sau đó. */
(function () {
  var KEY = 'giao-dien:vua-gui';

  function store(v) { try { if (v) sessionStorage.setItem(KEY, JSON.stringify(v)); else sessionStorage.removeItem(KEY); } catch (e) {} }
  function read() { try { return JSON.parse(sessionStorage.getItem(KEY) || 'null'); } catch (e) { return null; } }

  // 1. Ghi lại nút vừa bấm (form POST thường, không phải đăng nhập/đăng xuất).
  document.addEventListener('submit', function (e) {
    var f = e.target;
    if (e.defaultPrevented || !f || (f.method || '').toLowerCase() !== 'post') return;
    var act = f.getAttribute('action') || '';
    if (/\/dang-(nhap|xuat)/.test(act) || f.target === '_blank') return;
    var b = e.submitter;
    var label = b ? (b.textContent || b.value || '').trim() : '';
    store({ t: Date.now(), label: label.slice(0, 60) });
  });

  // 2. Trang mới hiện ra do app chuyển hướng sau khi lưu thành công -> báo "Đã lưu".
  function toast(text, kind) {
    var el = document.getElementById('toast');
    if (!el) return;
    el.textContent = text;
    el.className = 'toast ' + (kind || 'ok');
    el.hidden = false;
    requestAnimationFrame(function () { el.classList.add('show'); });
    setTimeout(function () { el.classList.remove('show'); setTimeout(function () { el.hidden = true; }, 300); }, 3200);
  }

  document.addEventListener('DOMContentLoaded', function () {
    var v = read();
    store(null);
    if (!v || Date.now() - v.t > 20000) return;
    var nav = (performance.getEntriesByType && performance.getEntriesByType('navigation')[0]) || {};
    var redirected = nav.redirectCount > 0 || (performance.navigation && performance.navigation.redirectCount > 0);
    // Trang đã tự báo (?ok=…) hoặc báo lỗi (?loi=…) thì không báo thêm.
    if (!redirected || /[?&](ok|loi)=/.test(location.search)) return;
    var l = (v.label || '').toLowerCase();
    var msg = (!l || l.indexOf('lưu') >= 0) ? 'Đã lưu' : 'Đã xong: ' + v.label;
    toast('✓ ' + msg);
  });

  // 3. Bấm ra ngoài thì đóng menu tài khoản và mục "Thêm".
  document.addEventListener('click', function (e) {
    document.querySelectorAll('details.user-menu[open], details.more-tabs[open]').forEach(function (d) {
      if (!d.contains(e.target)) d.removeAttribute('open');
    });
  });
  document.addEventListener('keydown', function (e) {
    if (e.key !== 'Escape') return;
    document.querySelectorAll('details.user-menu[open], details.more-tabs[open]').forEach(function (d) { d.removeAttribute('open'); });
    var t = document.getElementById('nav-open'); if (t) t.checked = false;
  });

  window.giaoDien = { toast: toast };

  /* ---------- Đợt 2: form nhập liệu thân thiện ---------- */
  var FIELDS = 'input:not([type=hidden]):not([type=submit]):not([type=button]), select, textarea';
  function labelOf(el) { return el.closest('label') || (el.id && document.querySelector('label[for="' + el.id + '"]')); }

  // a. Ô bắt buộc: thêm dấu * đỏ sau tên ô.
  function markRequired(root) {
    root.querySelectorAll('label input[required], label select[required], label textarea[required]').forEach(function (el) {
      var lb = labelOf(el);
      if (!lb || lb.classList.contains('check') || lb.querySelector('.req-star')) return;
      var t = lb.firstChild;
      while (t && t.nodeType === 3 && !t.textContent.trim()) t = t.nextSibling;
      if (!t || t.nodeType !== 3 || t.textContent.indexOf('*') >= 0) return;
      var star = document.createElement('span');
      star.className = 'req-star'; star.textContent = '*'; star.title = 'Bắt buộc';
      t.textContent = t.textContent.replace(/\s+$/, '');
      lb.insertBefore(star, t.nextSibling);
      lb.insertBefore(document.createTextNode(' '), star.nextSibling);
    });
  }

  // b. Báo lỗi ngay dưới ô (thay hộp báo lỗi tiếng Anh của trình duyệt).
  function showFieldError(el, msg) {
    var lb = labelOf(el) || el.parentNode;
    lb.classList.add('has-error');
    el.setAttribute('aria-invalid', 'true');
    var box = lb.querySelector('.field-error');
    if (!box) { box = document.createElement('span'); box.className = 'field-error'; lb.appendChild(box); }
    box.textContent = msg;
  }
  function clearFieldError(el) {
    var lb = labelOf(el) || el.parentNode;
    if (!lb || !lb.classList.contains('has-error')) return;
    lb.classList.remove('has-error');
    el.removeAttribute('aria-invalid');
    var box = lb.querySelector('.field-error'); if (box) box.remove();
  }
  function messageFor(el) {
    var v = el.validity;
    if (v.valueMissing) return el.type === 'file' ? 'Chưa chọn file.' : (el.tagName === 'SELECT' ? 'Chưa chọn mục này.' : 'Chưa điền ô này.');
    if (v.typeMismatch && el.type === 'email') return 'Email chưa đúng dạng, ví dụ ten@congty.vn.';
    if (v.typeMismatch && el.type === 'url') return 'Địa chỉ web phải bắt đầu bằng https://';
    if (v.rangeUnderflow) return 'Nhỏ nhất là ' + el.min + '.';
    if (v.rangeOverflow) return 'Lớn nhất là ' + el.max + '.';
    if (v.tooShort) return 'Cần ít nhất ' + el.minLength + ' ký tự.';
    if (v.tooLong) return 'Tối đa ' + el.maxLength + ' ký tự.';
    if (v.badInput || v.stepMismatch) return 'Giá trị chưa đúng.';
    if (v.patternMismatch) return el.title || 'Chưa đúng dạng.';
    return el.validationMessage;
  }
  var firstInvalid = null;
  document.addEventListener('invalid', function (e) {
    var el = e.target;
    e.preventDefault();
    showFieldError(el, messageFor(el));
    if (!firstInvalid) {
      firstInvalid = el;
      setTimeout(function () {
        if (firstInvalid) { firstInvalid.scrollIntoView({ block: 'center', behavior: 'smooth' }); firstInvalid.focus({ preventScroll: true }); }
        firstInvalid = null;
      }, 0);
    }
  }, true);
  document.addEventListener('input', function (e) { if (e.target.matches && e.target.matches(FIELDS)) clearFieldError(e.target); });
  document.addEventListener('change', function (e) { if (e.target.matches && e.target.matches(FIELDS)) clearFieldError(e.target); });

  // c. Lỗi app trả về (sau khi bấm Lưu) có ghi ô nào sai thì báo luôn tại ô đó.
  function pinServerError() {
    document.querySelectorAll('p.error[data-field]').forEach(function (p) {
      var name = p.getAttribute('data-field'); if (!name) return;
      var form = p.nextElementSibling && p.nextElementSibling.tagName === 'FORM' ? p.nextElementSibling : document;
      var el = form.querySelector('[name="' + name + '"]:not([type=hidden])');
      if (!el) return;
      showFieldError(el, p.textContent.trim());
      p.classList.add('error-pinned');
      el.scrollIntoView({ block: 'center' }); el.focus({ preventScroll: true });
    });
  }

  // d. Ô tiền: tự thêm dấu chấm nghìn (1.500.000). App đọc được cả số có dấu chấm.
  function fmtMoney(v) { var d = String(v).replace(/[^\d]/g, ''); return d ? d.replace(/^0+(?=\d)/, '').replace(/\B(?=(\d{3})+(?!\d))/g, '.') : ''; }
  function moneyFields(root) {
    root.querySelectorAll('input[data-money]').forEach(function (el) {
      if (el.readOnly) return;
      el.value = fmtMoney(el.value);
      el.addEventListener('input', function () {
        var pos = el.value.length - el.selectionStart;
        el.value = fmtMoney(el.value);
        var p = Math.max(0, el.value.length - pos); el.setSelectionRange(p, p);
      });
    });
  }

  // e. Ô tải file: kéo thả vào được, hiện tên file và ảnh xem trước.
  function fmtSize(n) { return n > 1048576 ? (n / 1048576).toFixed(1) + ' MB' : Math.max(1, Math.round(n / 1024)) + ' KB'; }
  function dropFiles(root) {
    root.querySelectorAll('input[type=file]').forEach(function (el) {
      if (el.dataset.plain !== undefined || el.closest('.pk-drop, .file-pick, .drop, [data-plain]') || el.hidden || el.style.display === 'none') return;
      var zone = document.createElement('div');
      zone.className = 'drop' + (el.classList.contains('file-inline') ? ' inline' : '');
      var img = /image/.test(el.accept || '') || !el.accept;
      zone.innerHTML = '<div class="drop-text"><b>Bấm để chọn file</b> hoặc kéo thả vào đây' +
        (el.accept ? '<small>' + el.accept.replace(/image\//g, '').replace(/,/g, ', ').toUpperCase() + '</small>' : '') + '</div><div class="drop-files"></div>';
      el.parentNode.insertBefore(zone, el);
      zone.insertBefore(el, zone.firstChild);
      var list = zone.querySelector('.drop-files');
      function show() {
        list.innerHTML = '';
        zone.classList.toggle('has-file', el.files.length > 0);
        Array.prototype.slice.call(el.files, 0, 12).forEach(function (f) {
          var row = document.createElement('div'); row.className = 'drop-file';
          if (img && /^image\//.test(f.type)) { var im = document.createElement('img'); im.alt = ''; im.src = URL.createObjectURL(f); row.appendChild(im); }
          var t = document.createElement('span'); t.textContent = f.name + ' · ' + fmtSize(f.size); row.appendChild(t);
          list.appendChild(row);
        });
        if (el.files.length > 12) { var more = document.createElement('div'); more.className = 'muted'; more.textContent = '… và ' + (el.files.length - 12) + ' file nữa'; list.appendChild(more); }
      }
      el.addEventListener('change', show);
      ['dragenter', 'dragover'].forEach(function (n) { zone.addEventListener(n, function (e) { e.preventDefault(); zone.classList.add('over'); }); });
      ['dragleave', 'drop'].forEach(function (n) { zone.addEventListener(n, function () { zone.classList.remove('over'); }); });
      zone.addEventListener('drop', function (e) {
        e.preventDefault();
        if (!e.dataTransfer || !e.dataTransfer.files.length) return;
        try { el.files = e.dataTransfer.files; } catch (err) { return; }
        el.dispatchEvent(new Event('change', { bubbles: true }));
      });
    });
  }

  // f. Ô mật khẩu: nút Hiện/Ẩn.
  function passwordToggles(root) {
    root.querySelectorAll('input[type=password]').forEach(function (el) {
      if (el.parentNode.classList.contains('pw-wrap')) return;
      var w = document.createElement('span'); w.className = 'pw-wrap';
      el.parentNode.insertBefore(w, el); w.appendChild(el);
      var b = document.createElement('button'); b.type = 'button'; b.className = 'pw-eye'; b.textContent = 'Hiện';
      b.setAttribute('aria-label', 'Hiện mật khẩu');
      b.addEventListener('click', function () { var on = el.type === 'password'; el.type = on ? 'text' : 'password'; b.textContent = on ? 'Ẩn' : 'Hiện'; });
      w.appendChild(b);
    });
  }

  // g. Đếm ký tự cho ô có giới hạn độ dài.
  function counters(root) {
    root.querySelectorAll('input[maxlength], textarea[maxlength]').forEach(function (el) {
      var max = +el.getAttribute('maxlength');
      if (max < 100 || el.dataset.noCount !== undefined || el.closest('table, .filters')) return;
      var lb = labelOf(el); if (!lb || lb.querySelector('.count')) return;
      var c = document.createElement('span'); c.className = 'count';
      function upd() { c.textContent = el.value.length + '/' + max; c.classList.toggle('near', el.value.length > max * .9); }
      el.addEventListener('input', upd); upd(); lb.appendChild(c);
    });
  }

  // h. Form dài: nút Lưu luôn nằm ở cuối màn hình; rời trang khi chưa lưu thì hỏi lại.
  function realFields(f) {
    return Array.prototype.filter.call(f.querySelectorAll(FIELDS), function (el) { return el.type !== 'checkbox' && el.type !== 'radio' && el.type !== 'file' && !el.readOnly; });
  }
  var dirty = new Set();
  function guardForms(root) {
    root.querySelectorAll('form[method=post], form[method=POST]').forEach(function (f) {
      if (f.dataset.noGuard !== undefined || f.closest('dialog')) return;
      var n = realFields(f).length;
      if (n >= 8) {
        f.classList.add('form-long');
        var acts = f.querySelectorAll(':scope > .actions');
        if (acts.length) acts[acts.length - 1].classList.add('save-sticky');
      }
      if (n < 3) return;
      f.addEventListener('input', function () { dirty.add(f); });
      f.addEventListener('change', function () { dirty.add(f); });
    });
  }
  window.addEventListener('beforeunload', function (e) {
    if (!dirty.size) return;
    e.preventDefault(); e.returnValue = '';
  });

  // i. Bấm gửi rồi thì khóa nút một lúc, tránh bấm hai lần thành lưu trùng.
  document.addEventListener('submit', function (e) {
    var f = e.target;
    dirty.delete(f);
    if (e.defaultPrevented || f.target === '_blank') return;
    var b = e.submitter;
    if (!b || b.tagName !== 'BUTTON' || b.classList.contains('link')) return;
    setTimeout(function () {
      if (e.defaultPrevented) return;
      b.disabled = true; b.classList.add('is-busy');
      setTimeout(function () { b.disabled = false; b.classList.remove('is-busy'); }, 8000);
    }, 0);
  });
  window.addEventListener('pageshow', function (e) {
    if (e.persisted) document.querySelectorAll('button.is-busy').forEach(function (b) { b.disabled = false; b.classList.remove('is-busy'); });
  });

  // k. Ô màu (mỗi dòng một mã #RRGGBB): hiện ô màu xem trước và nút chọn màu.
  function colorLists(root) {
    root.querySelectorAll('textarea[data-colors]').forEach(function (ta) {
      var bar = document.createElement('div'); bar.className = 'color-bar';
      ta.parentNode.insertBefore(bar, ta.nextSibling);
      function codes() { return ta.value.split(/\n/).map(function (s) { return s.trim(); }).filter(Boolean); }
      function draw() {
        bar.innerHTML = '';
        codes().forEach(function (c, i) {
          var ok = /^#[0-9a-f]{6}$/i.test(c);
          var chip = document.createElement('label'); chip.className = 'color-chip' + (ok ? '' : ' bad');
          chip.title = ok ? 'Bấm để đổi màu' : 'Mã chưa đúng dạng #RRGGBB';
          chip.innerHTML = '<span class="sw" style="background:' + (ok ? c : 'transparent') + '"></span><span>' + (i === 0 ? 'Màu chính' : i === 1 ? 'Màu nhấn' : 'Màu ' + (i + 1)) + '<br><code></code></span>';
          chip.querySelector('code').textContent = c;
          if (ok) {
            var pick = document.createElement('input'); pick.type = 'color'; pick.value = c.toLowerCase();
            pick.addEventListener('input', function () { var a = codes(); a[i] = pick.value.toUpperCase(); ta.value = a.join('\n'); ta.dispatchEvent(new Event('input', { bubbles: true })); draw(); });
            chip.appendChild(pick);
          }
          bar.appendChild(chip);
        });
        var add = document.createElement('label'); add.className = 'color-chip add'; add.innerHTML = '<span class="sw">＋</span><span>Thêm màu</span>';
        var np = document.createElement('input'); np.type = 'color'; np.value = '#e31b23';
        np.addEventListener('change', function () { var a = codes(); a.push(np.value.toUpperCase()); ta.value = a.join('\n'); ta.dispatchEvent(new Event('input', { bubbles: true })); draw(); });
        add.appendChild(np); bar.appendChild(add);
      }
      ta.addEventListener('change', draw); ta.addEventListener('blur', draw);
      draw();
    });
  }

  // m. Bảng trên điện thoại: mỗi dòng thành một thẻ, tên cột hiện trước giá trị.
  function stackTables(root) {
    root.querySelectorAll('table').forEach(function (t) {
      if (t.classList.contains('stack') || t.classList.contains('web-list') || t.dataset.noStack !== undefined || t.closest('.ed, .pk, .diff, .score-detail')) return;
      var heads = t.querySelectorAll('thead th');
      if (!heads.length || heads.length > 9) return;
      var names = Array.prototype.map.call(heads, function (th) { return th.textContent.trim(); });
      t.querySelectorAll('tbody tr').forEach(function (tr) {
        var i = 0;
        Array.prototype.forEach.call(tr.children, function (td) {
          if (names[i] && !td.hasAttribute('data-label')) td.setAttribute('data-label', names[i]);
          i += +(td.getAttribute('colspan') || 1);
        });
      });
      t.classList.add('stack');
    });
  }

  function enhance(root) {
    stackTables(root);
    markRequired(root); moneyFields(root); dropFiles(root); passwordToggles(root); counters(root); guardForms(root); colorLists(root);
  }
  // l. Phần gập lại: bấm link tới phần đó (hoặc mở trang có #phan) thì tự mở ra.
  function openTarget(hash) {
    if (!hash || hash.length < 2) return;
    var el; try { el = document.querySelector(hash); } catch (e) { return; }
    for (var d = el; d; d = d.parentElement) if (d.tagName === 'DETAILS' && !d.open) d.open = true;
  }
  window.addEventListener('hashchange', function () { openTarget(location.hash); });
  document.addEventListener('click', function (e) {
    var a = e.target.closest && e.target.closest('a[href^="#"]');
    if (a) openTarget(a.getAttribute('href'));
  });
  // Trong phần gập có báo lỗi thì mở sẵn.
  function openErrors() { document.querySelectorAll('details.fold').forEach(function (d) { if (d.querySelector('.error, .field-error')) d.open = true; }); }

  document.addEventListener('DOMContentLoaded', function () {
    enhance(document); openTarget(location.hash); openErrors(); pinServerError();
    try { var t = location.hash && document.querySelector(location.hash); if (t) t.scrollIntoView(); } catch (e) {}
  });
  window.giaoDien.enhance = enhance;
})();

/* Trang bài trên điện thoại (thiết kế lại 09/12/2026): nút chính của "Bước tiếp theo" hiện ở thanh dính đáy khi khối đó
   đã cuộn khỏi màn hình. Chỉ chép form có đúng một nút chính và không có ô nhập nào để form gửi đi y như bản gốc. */
(function () {
  var box = document.getElementById('buoc-tiep');
  if (!box || !window.IntersectionObserver) return;
  var main = null;
  box.querySelectorAll('form').forEach(function (f) {
    if (main) return;
    var visible = f.querySelectorAll('input:not([type=hidden]), textarea, select');
    var btns = f.querySelectorAll('button');
    if (visible.length || btns.length !== 1) return;
    var b = btns[0];
    if (b.classList.contains('secondary') || b.classList.contains('secondary-btn') || b.classList.contains('link')) return;
    main = f;
  });
  if (!main) return;
  var dock = document.createElement('div');
  dock.className = 'dock';
  dock.setAttribute('aria-label', 'Bước tiếp theo');
  var copy = main.cloneNode(true);
  copy.removeAttribute('id');
  dock.appendChild(copy);
  var more = document.createElement('a');
  more.href = '#buoc-tiep'; more.className = 'dock-more'; more.textContent = 'Xem thêm';
  dock.appendChild(more);
  (document.querySelector('main') || document.body).appendChild(dock);
  new IntersectionObserver(function (es) {
    es.forEach(function (e) { dock.classList.toggle('show', !e.isIntersecting); });
  }).observe(box);
})();
