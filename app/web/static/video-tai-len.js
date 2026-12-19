/* Tải file video thành phẩm từng phần (2 MB), thử lại khi mất mạng, chọn lại đúng file thì tải tiếp phần còn thiếu.
   Dùng chung: trang Video ngắn › #N của app (data-endpoint có sẵn id) và cổng tải lên cửa hàng 8025
   (ô chọn #vtp-pick gửi kèm video_id, data-after="o-lai": xong thì báo, không tải lại trang). */
(function () {
  var box = document.getElementById('vtp-up'), input = document.getElementById('vtp-file');
  if (!box || !input) return;
  var CHUNK = +box.dataset.chunk, MAX = +box.dataset.max, bar = box.querySelector('.vtp-bar'), msg = box.querySelector('.vtp-msg');
  var pick = document.getElementById('vtp-pick'), stay = box.dataset.after === 'o-lai';
  function say(t, bad) { msg.textContent = t; msg.className = 'small vtp-msg ' + (bad ? 'error' : 'muted'); }
  function uid() { var a = new Uint8Array(16); crypto.getRandomValues(a); return Array.prototype.map.call(a, function (x) { return ('0' + x.toString(16)).slice(-2); }).join(''); }
  input.addEventListener('change', function () {
    var f = input.files[0]; if (!f) return;
    var vid = pick ? pick.value : '';
    if (pick && !vid) { say('Chọn mục video thành phẩm trước, rồi chọn file.', true); input.value = ''; return; }
    if (f.size > MAX) { say('File quá lớn (tối đa ' + Math.round(MAX / 1048576) + ' MB).', true); input.value = ''; return; }
    /* Cùng một file chọn lại (sau khi mất mạng) thì dùng lại mã tải cũ: Z2 nhận tiếp từ phần còn thiếu. */
    var key = 'vtp-up-' + location.pathname + '-' + vid + '-' + f.name + '-' + f.size + '-' + (f.lastModified || 0), id;
    try { id = sessionStorage.getItem(key); } catch (e) { id = null; }
    if (!id || !/^[0-9a-f]{32}$/.test(id)) { id = uid(); try { sessionStorage.setItem(key, id); } catch (e) { /* bỏ qua */ } }
    var total = Math.max(1, Math.ceil(f.size / CHUNK)), tries = 0;
    input.disabled = true; if (pick) pick.disabled = true;
    bar.hidden = false; bar.firstElementChild.style.width = '0%'; say('Đang tải lên…');
    function forget() { try { sessionStorage.removeItem(key); } catch (e) { /* bỏ qua */ } }
    function stop() { input.value = ''; input.disabled = false; if (pick) pick.disabled = false; }  /* để chọn lại đúng file đó vẫn chạy */
    function send(i) {
      var fd = new FormData();
      fd.append('csrf', box.dataset.csrf); fd.append('upload_id', id); fd.append('index', i); fd.append('total', total);
      fd.append('size', f.size); fd.append('name', f.name);
      if (pick) fd.append('video_id', vid);
      fd.append('chunk', f.slice(i * CHUNK, Math.min(f.size, (i + 1) * CHUNK)), 'phan');
      /* Treo quá 2 phút (đường truyền đứng im) thì coi như mất kết nối và gửi lại phần này. */
      var ctl = window.AbortController ? new AbortController() : null, timer = ctl && setTimeout(function () { ctl.abort(); }, 120000);
      fetch(box.dataset.endpoint, { method: 'POST', body: fd, credentials: 'same-origin', signal: ctl ? ctl.signal : undefined })
        .then(function (r) {
          clearTimeout(timer);
          return r.text().then(function (t) {
            var j = null; try { j = JSON.parse(t); } catch (e) { j = null; }
            return { http: r.status, ok: r.ok, j: j, redirected: r.redirected };
          });
        }, function () { clearTimeout(timer); return { net: true }; })
        .then(function (res) {
          var j = res.j;
          if (res.net || (!j && res.http >= 500)) {
            /* Mất mạng thật hoặc Cloudflare/Z2 trả trang lỗi (502/524...): thử lại, gửi lại đúng phần này. */
            if (++tries > 8) {
              say(res.net ? 'Mất kết nối tới máy chủ. Kiểm tra mạng rồi chọn lại đúng file này, app tải tiếp phần còn thiếu.'
                          : 'Máy chủ trả lỗi ' + res.http + ' nhiều lần, báo kỹ thuật kiểm Z2.', true);
              stop(); return;
            }
            say((res.net ? 'Mất kết nối' : 'Máy chủ trả lỗi ' + res.http) + ', đang thử lại lần ' + tries + '/8…');
            setTimeout(function () { send(i); }, Math.min(15000, 2000 * tries)); return;
          }
          if (!j) {
            /* Trang HTML thay vì JSON: thường là hết phiên đăng nhập (chuyển về trang đăng nhập). */
            say(res.redirected || res.http === 200 ? 'Phiên đăng nhập đã hết, tải lại trang (F5), đăng nhập rồi chọn lại file.'
                                                    : 'Máy chủ trả lỗi ' + res.http + ', tải lại trang rồi thử lại.', true);
            stop(); return;
          }
          if (!res.ok || j.loi) { forget(); say(j.loi || 'Không tải lên được (lỗi ' + res.http + ').', true); stop(); return; }
          tries = 0;
          if (j.done) {
            forget(); bar.firstElementChild.style.width = '100%';
            if (stay) {
              say('Xong. Đã đưa "' + f.name + '" vào video #' + j.video_id + '. Z2 đang kiểm và nén (vài phút), xem và duyệt trong app Marketing › Video ngắn.');
              stop(); return;
            }
            say('Xong. Z2 đang kiểm và nén video…'); setTimeout(function () { location.reload(); }, 1500); return;
          }
          bar.firstElementChild.style.width = Math.round(100 * j.next / total) + '%';
          say('Đang tải lên… ' + Math.round(100 * j.next / total) + '%');
          send(j.next);
        });
    }
    send(0);
  });
})();
