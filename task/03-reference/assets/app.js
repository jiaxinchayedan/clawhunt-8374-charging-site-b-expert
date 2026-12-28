/* 橙砂能源 · 站点交互脚本（零构建，不引入第三方库）
   页面上的每个读数都从 assets/cases.js 算出；cases.js 由 tools/gen_data.py 从 cases.csv 写出。 */
(function () {
  'use strict';

  var CASES = window.CASES && window.CASES.length ? window.CASES : [];

  var TIERS = [
    { id: '60', name: '60 kW 档', min: 30, max: 90 },
    { id: '120', name: '120 kW 档', min: 90, max: 150 },
    { id: '180', name: '180 kW 档', min: 150, max: 210 },
    { id: '240', name: '240 kW 档', min: 210, max: 300 }
  ];

  var SORTS = {
    'payback-asc': { label: '回收期最短优先', key: paybackMonths, dir: 1 },
    'payback-desc': { label: '回收期最长优先', key: paybackMonths, dir: -1 },
    'perpile-asc': { label: '单桩投资最低优先', key: perPileCents, dir: 1 },
    'perpile-desc': { label: '单桩投资最高优先', key: perPileCents, dir: -1 }
  };

  var LIMITS = { spacesMin: 1, spacesMax: 500, hoursMin: 0.5, hoursMax: 24 };
  var BAND = 5; // 20% = 1/5，用整数比较，恰好 20% 计入
  var STORE_KEY = 'chengsha.inquiry.v1';
  var HINT_DEFAULT = '车位与日均时长留空表示不限；填入后，与案例相差超过 20% 的不计入。';
  var CALC_HINT_DEFAULT = '按车位与时长等比折算，未计规模效应。';

  /* ---------- 派生量 ---------- */

  function paybackMonths(c) {
    return c.invest_cents / c.monthly_saving_cents;
  }

  function perPileCents(c) {
    return c.invest_cents / c.pile_count;
  }

  function hours10(c) {
    return Math.round(c.daily_hours * 10);
  }

  function tierOf(powerKw) {
    for (var i = 0; i < TIERS.length; i++) {
      if (powerKw >= TIERS[i].min && powerKw < TIERS[i].max) return TIERS[i];
    }
    return TIERS[TIERS.length - 1];
  }

  function tierById(id) {
    for (var i = 0; i < TIERS.length; i++) {
      if (TIERS[i].id === id) return TIERS[i];
    }
    return null;
  }

  function inBand(c, spaces, h10) {
    if (spaces !== null && Math.abs(spaces - c.parking_spaces) * BAND > c.parking_spaces) return false;
    if (h10 !== null && Math.abs(h10 - hours10(c)) * BAND > hours10(c)) return false;
    return true;
  }

  /* ---------- 格式 ---------- */

  function fmtInt(n) {
    return String(n).replace(/\B(?=(\d{3})+(?!\d))/g, ',');
  }

  function fmtYuan(cents) {
    return '¥' + fmtInt(Math.round(cents / 100));
  }

  function fmtYuanDiv(numerator, denominator) {
    return fmtYuan(numerator / denominator);
  }

  function fmtMonths(x) {
    return x.toFixed(1);
  }

  function fmtHours(h) {
    return h.toFixed(1);
  }

  function pct(x) {
    var v = x * 100;
    if (Math.abs(v) < 0.05) return '±0.0%';
    return (v > 0 ? '+' : '-') + Math.abs(v).toFixed(1) + '%';
  }

  /* ---------- 小工具 ---------- */

  function byId(id) {
    return document.getElementById(id);
  }

  function el(tag, attrs, kids) {
    var node = document.createElement(tag);
    if (attrs) {
      Object.keys(attrs).forEach(function (k) {
        if (k === 'text') node.textContent = attrs[k];
        else node.setAttribute(k, attrs[k]);
      });
    }
    if (kids) {
      [].concat(kids).forEach(function (kid) {
        if (kid === null || kid === undefined) return;
        node.appendChild(typeof kid === 'string' ? document.createTextNode(kid) : kid);
      });
    }
    return node;
  }

  function param(name) {
    try {
      return new URLSearchParams(window.location.search).get(name);
    } catch (e) {
      return null;
    }
  }

  function findCase(id) {
    for (var i = 0; i < CASES.length; i++) {
      if (CASES[i].case_id === id) return CASES[i];
    }
    return null;
  }

  function sum(list, pick) {
    var total = 0;
    for (var i = 0; i < list.length; i++) total += pick(list[i]);
    return total;
  }

  function compareBy(sortId) {
    var s = SORTS[sortId] || SORTS['payback-asc'];
    return function (a, b) {
      var ka = s.key(a);
      var kb = s.key(b);
      if (ka !== kb) return ka < kb ? -s.dir : s.dir;
      return a.case_id < b.case_id ? -1 : a.case_id > b.case_id ? 1 : 0;
    };
  }

  /* ---------- 咨询单（本机保存） ---------- */

  function readInquiry() {
    var raw = null;
    try {
      if (window.name) {
        var w = JSON.parse(window.name);
        if (w && Array.isArray(w.inquiry)) raw = w.inquiry;
      }
    } catch (e) {
      raw = null;
    }
    if (!raw) {
      try {
        raw = JSON.parse(window.localStorage.getItem(STORE_KEY));
      } catch (e2) {
        raw = null;
      }
    }
    var out = [];
    var seen = {};
    if (Array.isArray(raw)) {
      for (var i = 0; i < raw.length; i++) {
        var id = String(raw[i]);
        if (!seen[id] && findCase(id)) {
          seen[id] = true;
          out.push(id);
        }
      }
    }
    return out;
  }

  function writeInquiry(list) {
    try {
      window.localStorage.setItem(STORE_KEY, JSON.stringify(list));
    } catch (e) {
      /* 本机存储不可用时，同一标签页内靠 window.name 传递 */
    }
    try {
      window.name = JSON.stringify({ inquiry: list });
    } catch (e2) {
      /* 忽略 */
    }
    updateBadge();
  }

  function updateBadge() {
    var badge = byId('nav-badge');
    if (!badge) return;
    var n = readInquiry().length;
    if (n > 0) {
      badge.textContent = String(n);
      badge.hidden = false;
    } else {
      badge.textContent = '';
      badge.hidden = true;
    }
  }

  /* ---------- 首页 ---------- */

  function initHome() {
    if (!CASES.length) return;
    var paybacks = CASES.map(paybackMonths);
    byId('h-payback').textContent = fmtMonths(Math.min.apply(null, paybacks));
    byId('h-perpile').textContent = fmtInt(
      Math.round(sum(CASES, function (c) { return c.invest_cents; }) / sum(CASES, function (c) { return c.pile_count; }) / 100)
    );
    byId('h-spaces').textContent = fmtInt(sum(CASES, function (c) { return c.parking_spaces; }));
    byId('h-total').textContent = String(CASES.length);

    var top = CASES.slice().sort(compareBy('payback-asc')).slice(0, 5);
    var body = byId('featured-body');
    top.forEach(function (c) {
      body.appendChild(
        el('tr', { class: 'case-row' }, [
          el('th', { scope: 'row' }, el('a', { class: 'row-link strong', href: 'case.html?id=' + encodeURIComponent(c.case_id), text: c.case_id })),
          el('td', { text: c.industry }),
          el('td', { class: 'num', text: c.power_kw + ' kW' }),
          el('td', { class: 'num', text: String(c.pile_count) }),
          el('td', { class: 'num', text: String(c.parking_spaces) }),
          el('td', { class: 'num strong', text: fmtMonths(paybackMonths(c)) + ' 个月' }),
          el('td', { class: 'num', text: fmtYuanDiv(c.invest_cents, c.pile_count) }),
          el('td', null, el('a', { href: 'case.html?id=' + encodeURIComponent(c.case_id), text: '案例页' }))
        ])
      );
    });
  }

  /* ---------- 案例库 ---------- */

  function normalizeSpaces(raw) {
    if (raw === '') return { value: null, warn: null };
    var n = Number(raw);
    if (!isFinite(n)) return { value: undefined, warn: '车位请填 1–500 的整数。' };
    if (n <= 0) return { value: LIMITS.spacesMin, warn: '车位不能小于 1，已按 1 个车位计算。' };
    if (n > LIMITS.spacesMax) return { value: LIMITS.spacesMax, warn: '车位超过上限 500，已按 500 个车位计算。' };
    if (n % 1 !== 0) return { value: Math.round(n), warn: '车位需为整数，已按 ' + Math.round(n) + ' 个车位计算。' };
    return { value: n, warn: null };
  }

  function normalizeHours(raw) {
    if (raw === '') return { value: null, warn: null };
    var v = Number(raw);
    if (!isFinite(v)) return { value: undefined, warn: '日均时长请填 0.5–24 的数字。' };
    if (v < LIMITS.hoursMin) return { value: Math.round(LIMITS.hoursMin * 10), warn: '日均时长不能小于 0.5，已按 0.5 小时计算。' };
    if (v > LIMITS.hoursMax) return { value: Math.round(LIMITS.hoursMax * 10), warn: '日均时长超过上限 24，已按 24 小时计算。' };
    return { value: Math.round(v * 10), warn: null };
  }

  function initCases() {
    var selIndustry = byId('f-industry');
    var selTier = byId('f-tier');
    var selSort = byId('f-sort');
    var inSpaces = byId('f-spaces');
    var inHours = byId('f-hours');
    var hint = byId('f-hint');
    var tbody = byId('cases-body');
    var table = byId('cases-table');
    var empty = byId('empty-state');
    var emptyDesc = byId('empty-desc');
    var rCount = byId('r-count');
    var rPayback = byId('r-payback');
    var rPerPile = byId('r-perpile');
    var uPayback = byId('u-payback');
    var uPerPile = byId('u-perpile');

    var state = { industry: '', tier: '', sort: 'payback-asc', spaces: null, hours10: null };
    var openId = null;

    var industries = [];
    CASES.forEach(function (c) {
      if (industries.indexOf(c.industry) < 0) industries.push(c.industry);
    });
    industries.forEach(function (name) {
      selIndustry.appendChild(el('option', { value: name, text: name }));
    });
    TIERS.forEach(function (t) {
      selTier.appendChild(el('option', { value: t.id, text: t.name + '（' + t.min + '–' + (t.max - 1) + ' kW）' }));
    });
    Object.keys(SORTS).forEach(function (id) {
      selSort.appendChild(el('option', { value: id, text: SORTS[id].label }));
    });

    function readQuery() {
      var q;
      try {
        q = new URLSearchParams(window.location.search);
      } catch (e) {
        return;
      }
      var ind = q.get('industry') || '';
      if (industries.indexOf(ind) >= 0) state.industry = ind;
      var tier = q.get('tier') || '';
      for (var i = 0; i < TIERS.length; i++) {
        if (TIERS[i].id === tier) state.tier = tier;
      }
      var sort = q.get('sort') || '';
      if (SORTS[sort]) state.sort = sort;
      var sp = q.get('spaces');
      if (sp && /^\d+$/.test(sp)) {
        var n = parseInt(sp, 10);
        if (n >= LIMITS.spacesMin && n <= LIMITS.spacesMax) state.spaces = n;
      }
      var ho = q.get('hours');
      if (ho && /^\d+(\.\d)?$/.test(ho)) {
        var v = parseFloat(ho);
        if (v >= LIMITS.hoursMin && v <= LIMITS.hoursMax) state.hours10 = Math.round(v * 10);
      }
    }

    function syncControls() {
      selIndustry.value = state.industry;
      selTier.value = state.tier;
      selSort.value = state.sort;
      inSpaces.value = state.spaces === null ? '' : String(state.spaces);
      inHours.value = state.hours10 === null ? '' : fmtHours(state.hours10 / 10);
    }

    function buildQuery() {
      var p = new URLSearchParams();
      if (state.industry) p.set('industry', state.industry);
      if (state.tier) p.set('tier', state.tier);
      if (state.sort !== 'payback-asc') p.set('sort', state.sort);
      if (state.spaces !== null) p.set('spaces', String(state.spaces));
      if (state.hours10 !== null) p.set('hours', fmtHours(state.hours10 / 10));
      return p.toString();
    }

    function pushQuery() {
      var qs = buildQuery();
      try {
        window.history.replaceState(null, '', qs ? '?' + qs : window.location.pathname);
      } catch (e) {
        /* file:// 下个别浏览器不允许改地址栏，不影响筛选 */
      }
    }

    function setHint(text, warn) {
      hint.textContent = text;
      hint.setAttribute('data-state', warn ? 'warn' : 'info');
    }

    function matches(c) {
      if (state.industry && c.industry !== state.industry) return false;
      if (state.tier && tierOf(c.power_kw).id !== state.tier) return false;
      return inBand(c, state.spaces, state.hours10);
    }

    function describe() {
      var parts = [];
      parts.push('行业 ' + (state.industry || '全部'));
      parts.push('功率档 ' + (state.tier ? tierById(state.tier).name : '全部'));
      if (state.spaces !== null) parts.push('车位 ' + state.spaces + ' 个');
      if (state.hours10 !== null) parts.push('日均时长 ' + fmtHours(state.hours10 / 10) + ' 小时');
      return '当前条件：' + parts.join(' · ') + '。';
    }

    function caseHref(id) {
      var ref = buildQuery();
      return 'case.html?id=' + encodeURIComponent(id) + (ref ? '&ref=' + encodeURIComponent(ref) : '');
    }

    function buildRow(c) {
      var isOpen = c.case_id === openId;
      var tr = el('tr', { class: 'case-row' + (isOpen ? ' is-open' : ''), 'data-id': c.case_id });
      if (isOpen) tr.setAttribute('data-accent', 'current');
      var toggle = el('button', {
        type: 'button',
        class: 'row-toggle',
        'aria-expanded': isOpen ? 'true' : 'false',
        'aria-controls': 'd-' + c.case_id,
        text: c.case_id
      });
      tr.appendChild(el('th', { scope: 'row' }, toggle));
      tr.appendChild(el('td', { text: c.industry }));
      tr.appendChild(el('td', { class: 'num', text: c.power_kw + ' kW' }));
      tr.appendChild(el('td', { class: 'num', text: String(c.pile_count) }));
      tr.appendChild(el('td', { class: 'num', text: String(c.parking_spaces) }));
      tr.appendChild(el('td', { class: 'num', text: fmtHours(c.daily_hours) + ' 小时' }));
      tr.appendChild(el('td', { class: 'num', text: fmtYuan(c.invest_cents) }));
      tr.appendChild(el('td', { class: 'num', text: fmtYuan(c.monthly_saving_cents) }));
      tr.appendChild(el('td', { class: 'num strong', text: fmtMonths(paybackMonths(c)) + ' 个月' }));
      tr.appendChild(el('td', { class: 'num', text: fmtYuanDiv(c.invest_cents, c.pile_count) }));
      tr.appendChild(el('td', null, el('a', { href: caseHref(c.case_id), text: '案例页' })));
      return tr;
    }

    function buildDetail(c) {
      var tr = el('tr', { class: 'detail-row', id: 'd-' + c.case_id, 'data-accent': 'current' });
      var td = el('td', { class: 'detail-cell', colspan: '11' });
      var box = el('div', { class: 'detail' });

      var metrics = el('dl', { class: 'metrics' });
      [
        ['每车位投资', fmtYuanDiv(c.invest_cents, c.parking_spaces)],
        ['月节省每桩', fmtYuanDiv(c.monthly_saving_cents, c.pile_count)],
        ['每桩车位', (c.parking_spaces / c.pile_count).toFixed(1) + ' 个']
      ].forEach(function (m) {
        metrics.appendChild(el('div', { class: 'metric' }, [el('dt', { text: m[0] }), el('dd', { text: m[1] })]));
      });
      box.appendChild(el('div', { class: 'detail-side' }, [
        metrics,
        el('a', { class: 'link', href: caseHref(c.case_id), text: '案例页列出全部派生指标' })
      ]));

      var calc = el('div', { class: 'calc' });
      calc.appendChild(el('p', { class: 'calc-title', text: '按我的场地估算' }));

      var fromFilter = state.spaces !== null && state.hours10 !== null;
      var spacesInput = el('input', {
        type: 'number',
        class: 'control control-sm',
        inputmode: 'numeric',
        min: String(LIMITS.spacesMin),
        max: String(LIMITS.spacesMax),
        step: '1',
        id: 'calc-spaces-' + c.case_id,
        value: String(fromFilter ? state.spaces : c.parking_spaces)
      });
      var hoursInput = el('input', {
        type: 'number',
        class: 'control control-sm',
        inputmode: 'decimal',
        min: String(LIMITS.hoursMin),
        max: String(LIMITS.hoursMax),
        step: '0.5',
        id: 'calc-hours-' + c.case_id,
        value: fmtHours(fromFilter ? state.hours10 / 10 : c.daily_hours)
      });
      var f1 = el('label', { class: 'field' }, [el('span', { class: 'field-label', text: '车位（个）' }), spacesInput]);
      var f2 = el('label', { class: 'field' }, [el('span', { class: 'field-label', text: '日均时长（小时）' }), hoursInput]);
      calc.appendChild(f1);
      calc.appendChild(f2);

      var out = el('output', { id: 'calc-months-' + c.case_id, 'for': 'calc-spaces-' + c.case_id + ' calc-hours-' + c.case_id });
      var verdict = el('span', { id: 'calc-verdict-' + c.case_id });
      calc.appendChild(el('p', { class: 'calc-out' }, ['估算回收期 ', out, ' 个月 · ', verdict]));
      var calcHint = el('p', { class: 'note calc-hint', id: 'calc-hint-' + c.case_id, role: 'status' });
      calc.appendChild(calcHint);

      function setCalcHint(text, warn) {
        calcHint.textContent = text;
        calcHint.setAttribute('data-state', warn ? 'warn' : 'info');
      }

      // 钳制提示要留到数值被改掉为止：记下脚本写进输入框的文字与当时的提示
      var lastS = null, lastH = null, writtenS = null, writtenH = null, memoS = null, memoH = null;

      function compute() {
        var sRaw = spacesInput.value.trim();
        var hRaw = hoursInput.value.trim();
        var s = normalizeSpaces(sRaw);
        var h = normalizeHours(hRaw);
        var ws = s.warn || (sRaw === writtenS && s.value === lastS ? memoS : null);
        var wh = h.warn || (hRaw === writtenH && h.value === lastH ? memoH : null);
        var warn = ws || wh;
        if (s.value === undefined || h.value === undefined || s.value === null || h.value === null) {
          out.textContent = '—';
          verdict.textContent = '请先填全车位与日均时长';
        } else {
          var est = paybackMonths(c) * (c.parking_spaces / s.value) * (c.daily_hours / (h.value / 10));
          out.textContent = fmtMonths(est);
          var okS = Math.abs(s.value - c.parking_spaces) * BAND <= c.parking_spaces;
          var okH = Math.abs(h.value - hours10(c)) * BAND <= hours10(c);
          verdict.textContent =
            '车位 ' + pct((s.value - c.parking_spaces) / c.parking_spaces) +
            '，时长 ' + pct((h.value / 10 - c.daily_hours) / c.daily_hours) +
            '，' + (okS && okH ? '在 ±20% 区间内' : '超出 ±20% 区间');
        }
        setCalcHint(warn || CALC_HINT_DEFAULT, !!warn);
        memoS = ws;
        memoH = wh;
        lastS = s.value;
        lastH = h.value;
      }

      spacesInput.addEventListener('input', function () {
        var r = normalizeSpaces(spacesInput.value.trim());
        if (r.value === undefined) return;
        compute();
        if (r.value !== null && r.value <= LIMITS.spacesMin && r.warn) {
          spacesInput.value = String(r.value);
          writtenS = spacesInput.value;
        }
      });
      spacesInput.addEventListener('change', function () {
        var r = normalizeSpaces(spacesInput.value.trim());
        if (r.value === undefined) {
          spacesInput.value = String(lastS === null || lastS === undefined ? c.parking_spaces : lastS);
        } else {
          spacesInput.value = r.value === null ? '' : String(r.value);
        }
        writtenS = spacesInput.value;
        compute();
      });
      hoursInput.addEventListener('input', function () {
        var r = normalizeHours(hoursInput.value.trim());
        if (r.value === undefined) return;
        compute();
      });
      hoursInput.addEventListener('change', function () {
        var r = normalizeHours(hoursInput.value.trim());
        if (r.value === undefined) {
          hoursInput.value = fmtHours(lastH === null || lastH === undefined ? c.daily_hours : lastH / 10);
        } else {
          hoursInput.value = r.value === null ? '' : fmtHours(r.value / 10);
        }
        writtenH = hoursInput.value;
        compute();
      });

      box.appendChild(calc);
      td.appendChild(box);
      tr.appendChild(td);
      setCalcHint(CALC_HINT_DEFAULT, false);
      compute();
      return tr;
    }

    function render() {
      var rows = CASES.filter(matches).sort(compareBy(state.sort));

      rCount.textContent = String(rows.length);
      if (rows.length) {
        rPayback.textContent = fmtMonths(Math.min.apply(null, rows.map(paybackMonths)));
        rPerPile.textContent = fmtInt(
          Math.round(sum(rows, function (c) { return c.invest_cents; }) / sum(rows, function (c) { return c.pile_count; }) / 100)
        );
        uPayback.hidden = false;
        uPerPile.hidden = false;
      } else {
        rPayback.textContent = '暂无';
        rPerPile.textContent = '暂无';
        uPayback.hidden = true;
        uPerPile.hidden = true;
      }

      var stillThere = rows.some(function (c) { return c.case_id === openId; });
      if (!stillThere) openId = null;

      tbody.textContent = '';
      if (rows.length) {
        table.hidden = false;
        empty.hidden = true;
        rows.forEach(function (c) {
          tbody.appendChild(buildRow(c));
          if (c.case_id === openId) tbody.appendChild(buildDetail(c));
        });
      } else {
        table.hidden = true;
        empty.hidden = false;
        emptyDesc.textContent = describe();
      }
      pushQuery();
    }

    function toggle(id) {
      var focused = document.activeElement && document.activeElement.classList.contains('row-toggle');
      openId = openId === id ? null : id;
      render();
      if (focused) {
        var btn = tbody.querySelector('tr[data-id="' + id + '"] .row-toggle');
        if (btn) btn.focus();
      }
    }

    tbody.addEventListener('click', function (ev) {
      var tr = ev.target.closest ? ev.target.closest('tr.case-row') : null;
      if (!tr || ev.target.closest('a')) return;
      toggle(tr.getAttribute('data-id'));
    });

    // 钳制提示要留到数值被改掉为止：记下脚本写进输入框的文字与当时的提示
    var memo = { spaces: null, hours: null };
    var written = { spaces: null, hours: null };

    function applySpaces(fromChange) {
      var raw = inSpaces.value.trim();
      var r = normalizeSpaces(raw);
      var prev = state.spaces;
      if (r.value === undefined) {
        if (!fromChange) return;
        inSpaces.value = prev === null ? '' : String(prev);
        setHint(r.warn, true);
        return;
      }
      state.spaces = r.value;
      var text = r.value === null ? '' : String(r.value);
      var warn = r.warn || (raw === written.spaces && r.value === prev ? memo.spaces : null);
      if (fromChange) {
        inSpaces.value = text;
        written.spaces = text;
      } else if (r.value !== null && r.value <= LIMITS.spacesMin && r.warn) {
        inSpaces.value = text;
        written.spaces = text;
      }
      memo.spaces = warn;
      setHint(warn || HINT_DEFAULT, !!warn);
      if (state.spaces !== prev) render();
    }

    function applyHours(fromChange) {
      var raw = inHours.value.trim();
      var r = normalizeHours(raw);
      var prev = state.hours10;
      if (r.value === undefined) {
        if (!fromChange) return;
        inHours.value = prev === null ? '' : fmtHours(prev / 10);
        setHint(r.warn, true);
        return;
      }
      state.hours10 = r.value;
      var text = r.value === null ? '' : fmtHours(r.value / 10);
      var warn = r.warn || (raw === written.hours && r.value === prev ? memo.hours : null);
      if (fromChange) {
        inHours.value = text;
        written.hours = text;
      }
      memo.hours = warn;
      setHint(warn || HINT_DEFAULT, !!warn);
      if (state.hours10 !== prev) render();
    }

    function reset() {
      state = { industry: '', tier: '', sort: 'payback-asc', spaces: null, hours10: null };
      openId = null;
      memo.spaces = null;
      memo.hours = null;
      written.spaces = null;
      written.hours = null;
      syncControls();
      setHint(HINT_DEFAULT, false);
      render();
    }

    inSpaces.addEventListener('input', function () { applySpaces(false); });
    inSpaces.addEventListener('change', function () { applySpaces(true); });
    inHours.addEventListener('input', function () { applyHours(false); });
    inHours.addEventListener('change', function () { applyHours(true); });
    selIndustry.addEventListener('change', function () { state.industry = selIndustry.value; render(); });
    selTier.addEventListener('change', function () { state.tier = selTier.value; render(); });
    selSort.addEventListener('change', function () { state.sort = selSort.value; render(); });
    byId('f-reset').addEventListener('click', reset);
    byId('empty-reset').addEventListener('click', reset);

    readQuery();
    syncControls();
    setHint(HINT_DEFAULT, false);
    render();
  }

  /* ---------- 案例页 ---------- */

  function initCase() {
    var id = param('id');
    var c = findCase(id);
    var content = byId('case-content');
    var missing = byId('case-missing');
    if (!c) {
      content.hidden = true;
      missing.hidden = false;
      return;
    }
    content.hidden = false;
    missing.hidden = true;

    byId('case-title').textContent = '案例 ' + c.case_id;
    byId('case-sub').textContent = c.industry + ' · ' + tierOf(c.power_kw).name + ' · ' + c.pile_count + ' 桩 · ' + c.parking_spaces + ' 个车位';
    document.title = '案例 ' + c.case_id + ' · 橙砂能源园区充电设施官网｜企业官网 · Visual Coding 网站开发 · 专家';

    var facts = byId('case-facts');
    [
      ['案例编号', c.case_id],
      ['行业', c.industry],
      ['功率', c.power_kw + ' kW'],
      ['桩数', String(c.pile_count)],
      ['车位', String(c.parking_spaces)],
      ['日均时长', fmtHours(c.daily_hours) + ' 小时'],
      ['投资', fmtYuan(c.invest_cents)],
      ['月节省', fmtYuan(c.monthly_saving_cents)]
    ].forEach(function (f) {
      facts.appendChild(el('dt', { text: f[0] }));
      facts.appendChild(el('dd', { text: f[1] }));
    });

    var derived = byId('case-derived');
    [
      ['回收期', fmtMonths(paybackMonths(c)) + ' 个月'],
      ['单桩投资', fmtYuanDiv(c.invest_cents, c.pile_count)],
      ['每车位投资', fmtYuanDiv(c.invest_cents, c.parking_spaces)],
      ['月节省每桩', fmtYuanDiv(c.monthly_saving_cents, c.pile_count)],
      ['每桩车位', (c.parking_spaces / c.pile_count).toFixed(1) + ' 个']
    ].forEach(function (f) {
      derived.appendChild(el('dt', { text: f[0] }));
      derived.appendChild(el('dd', { text: f[1] }));
    });

    var btn = byId('case-add');
    var hint = byId('case-hint');
    function refresh() {
      var list = readInquiry();
      var inside = list.indexOf(c.case_id) >= 0;
      btn.textContent = inside ? '已在咨询单，点此移除' : '加入咨询单';
      btn.setAttribute('aria-pressed', inside ? 'true' : 'false');
      hint.textContent = inside ? '已加入咨询单，共 ' + list.length + ' 个案例。' : '';
    }
    btn.addEventListener('click', function () {
      var list = readInquiry();
      var i = list.indexOf(c.case_id);
      if (i >= 0) list.splice(i, 1);
      else list.push(c.case_id);
      writeInquiry(list);
      refresh();
    });
    refresh();

    var ref = param('ref') || '';
    if (/^[A-Za-z0-9_=&%.+\-\u4e00-\u9fa5]*$/.test(ref)) {
      byId('case-back').setAttribute('href', ref ? 'cases.html?' + ref : 'cases.html');
    }
  }

  /* ---------- 合作咨询 ---------- */

  function initContact() {
    var form = byId('contact-form');
    var stepsBox = byId('steps');
    var tabs = [].slice.call(document.querySelectorAll('.step-tab'));
    var steps = [].slice.call(document.querySelectorAll('.step'));
    var list = byId('inq-list');
    var empty = byId('inq-empty');
    var send = byId('c-send');
    var sendHint = byId('send-hint');
    var review = byId('review');
    var success = byId('c-success');
    var summary = byId('c-summary');
    var fields = { name: byId('c-name'), phone: byId('c-phone'), email: byId('c-email'), note: byId('c-note') };
    var errs = { name: byId('e-name'), phone: byId('e-phone'), email: byId('e-email'), note: byId('e-note') };
    var fieldStep = { name: 2, phone: 2, email: 2, note: 3 };

    function goto(n) {
      steps.forEach(function (s) {
        s.hidden = Number(s.getAttribute('data-step')) !== n;
      });
      tabs.forEach(function (t) {
        if (Number(t.getAttribute('data-step')) === n) {
          t.setAttribute('aria-current', 'step');
          t.setAttribute('data-accent', 'current');
        } else {
          t.removeAttribute('aria-current');
          t.removeAttribute('data-accent');
        }
      });
    }

    function updateReview() {
      var ids = readInquiry();
      var rows = [
        ['咨询单', ids.length ? ids.length + ' 个案例（' + ids.join('、') + '）' : '空'],
        ['姓名', fields.name.value.trim() || '未填'],
        ['联系电话', fields.phone.value.trim() || '未填'],
        ['邮箱', fields.email.value.trim() || '未填']
      ];
      review.textContent = '';
      rows.forEach(function (r) {
        review.appendChild(el('p', null, [r[0] + '：', el('strong', { text: r[1] })]));
      });
    }

    function renderList() {
      var ids = readInquiry();
      list.textContent = '';
      ids.forEach(function (id) {
        var c = findCase(id);
        if (!c) return;
        var remove = el('button', { type: 'button', class: 'btn', text: '移除' });
        remove.addEventListener('click', function () {
          var next = readInquiry().filter(function (x) { return x !== id; });
          writeInquiry(next);
          renderList();
        });
        list.appendChild(
          el('li', { class: 'inq-item' }, [
            el('div', null, [
              el('p', { class: 'inq-title', text: c.case_id + ' · ' + c.industry }),
              el('p', { class: 'inq-meta', text: c.power_kw + ' kW · ' + c.pile_count + ' 桩 · ' + c.parking_spaces + ' 个车位 · 回收期 ' + fmtMonths(paybackMonths(c)) + ' 个月 · 单桩投资 ' + fmtYuanDiv(c.invest_cents, c.pile_count) })
            ]),
            remove
          ])
        );
      });
      empty.hidden = ids.length > 0;
      list.hidden = ids.length === 0;
      send.disabled = ids.length === 0;
      sendHint.textContent = ids.length === 0
        ? '咨询单为空，不能发送。请先到案例页把案例加入咨询单。'
        : '查对无误后点击发送。';
      updateReview();
    }

    function setError(key, msg) {
      errs[key].textContent = msg;
      fields[key].setAttribute('aria-invalid', 'true');
    }

    function clearError(key) {
      errs[key].textContent = '';
      fields[key].removeAttribute('aria-invalid');
    }

    function validate() {
      var bad = [];
      var name = fields.name.value.trim();
      if (name.length < 2 || name.length > 20) {
        setError('name', '请填写姓名（2–20 个字）。');
        bad.push('name');
      } else clearError('name');

      var phone = fields.phone.value.trim();
      if (!/^1[3-9]\d{9}$/.test(phone) && !/^0\d{2,3}-?\d{7,8}$/.test(phone)) {
        setError('phone', '请填写 11 位手机号或区号-座机号。');
        bad.push('phone');
      } else clearError('phone');

      var email = fields.email.value.trim();
      if (!/^[^\s@]+@[^\s@]+\.[A-Za-z]{2,}$/.test(email)) {
        setError('email', '请填写有效的邮箱地址。');
        bad.push('email');
      } else clearError('email');

      var note = fields.note.value.trim();
      if (note.length < 10 || note.length > 500) {
        setError('note', '请填写留言（10–500 个字）。');
        bad.push('note');
      } else clearError('note');
      return bad;
    }

    tabs.forEach(function (t) {
      t.addEventListener('click', function () {
        goto(Number(t.getAttribute('data-step')));
      });
    });
    [].slice.call(document.querySelectorAll('[data-go]')).forEach(function (b) {
      b.addEventListener('click', function () {
        goto(Number(b.getAttribute('data-go')));
      });
    });
    Object.keys(fields).forEach(function (k) {
      fields[k].addEventListener('input', function () {
        clearError(k);
        updateReview();
      });
    });

    form.addEventListener('submit', function (ev) {
      ev.preventDefault();
      if (send.disabled) return;
      var bad = validate();
      if (bad.length) {
        goto(fieldStep[bad[0]]);
        fields[bad[0]].focus();
        return;
      }
      var ids = readInquiry();
      summary.textContent = '';
      [
        ['咨询单', ids.length + ' 个案例（' + ids.join('、') + '）'],
        ['姓名', fields.name.value.trim()],
        ['联系电话', fields.phone.value.trim()],
        ['邮箱', fields.email.value.trim()],
        ['留言', fields.note.value.trim()]
      ].forEach(function (r) {
        summary.appendChild(el('dt', { text: r[0] }));
        summary.appendChild(el('dd', { text: r[1] }));
      });
      form.hidden = true;
      stepsBox.hidden = true;
      success.hidden = false;
    });

    byId('c-again').addEventListener('click', function () {
      form.reset();
      Object.keys(fields).forEach(clearError);
      success.hidden = true;
      form.hidden = false;
      stepsBox.hidden = false;
      goto(1);
      renderList();
    });

    renderList();
    goto(1);
  }

  /* ---------- 启动 ---------- */

  var page = document.body.getAttribute('data-page');
  if (page === 'index') initHome();
  else if (page === 'cases') initCases();
  else if (page === 'case') initCase();
  else if (page === 'contact') initContact();
  updateBadge();
})();
