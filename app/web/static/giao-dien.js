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
})();
