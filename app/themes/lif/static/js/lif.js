/* Tema LIF · comportamiento. Cada bloque se activa solo si su elemento existe en la página. */
(function () {
  'use strict';
  var $ = function (s, r) { return (r || document).querySelector(s); };
  var $$ = function (s, r) { return Array.prototype.slice.call((r || document).querySelectorAll(s)); };
  var reducir = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;

  /* ───── Nav: transparente sobre el hero, sólido al salir de él; barra de progreso ───── */
  var nav = $('#nav'), prog = $('#progress'), hero = $('#hero');
  function onScroll() {
    var y = window.scrollY, max = document.documentElement.scrollHeight - window.innerHeight;
    var limite = hero ? Math.max(hero.offsetHeight - 90, 40) : 40;
    if (nav) nav.classList.toggle('solid', y > limite || !hero);
    if (prog) prog.style.transform = 'scaleX(' + (max > 0 ? y / max : 0) + ')';
  }
  window.addEventListener('scroll', onScroll, { passive: true });
  window.addEventListener('resize', onScroll);
  onScroll();

  /* ───── Menú "Más": panel en PC, hoja inferior en celular ───── */
  var menuMas = $('#more-menu'), btnMas = $('#more-btn');
  if (menuMas && btnMas) {
    var cerrarMas = function () { menuMas.classList.remove('open'); btnMas.setAttribute('aria-expanded', 'false'); };
    btnMas.addEventListener('click', function (e) {
      e.stopPropagation();
      var abrir = !menuMas.classList.contains('open');
      menuMas.classList.toggle('open', abrir);
      btnMas.setAttribute('aria-expanded', abrir ? 'true' : 'false');
    });
    document.addEventListener('click', function (e) { if (!menuMas.contains(e.target)) cerrarMas(); });
    document.addEventListener('keydown', function (e) { if (e.key === 'Escape') { cerrarMas(); btnMas.focus(); } });
  }
  var btnHoja = $('#sheet-btn'), hoja = $('#sheet'), fondoHoja = $('#sheet-back');
  if (btnHoja && hoja) {
    var abrirHoja = function (si) {
      document.body.classList.toggle('sheet-open', si);
      btnHoja.setAttribute('aria-expanded', si ? 'true' : 'false');
    };
    btnHoja.addEventListener('click', function () { abrirHoja(!document.body.classList.contains('sheet-open')); });
    if (fondoHoja) fondoHoja.addEventListener('click', function () { abrirHoja(false); });
    document.addEventListener('keydown', function (e) { if (e.key === 'Escape') abrirHoja(false); });
  }

  /* ───── Reveal: .rv aparece al entrar al viewport; .in dispara también las filas escalonadas ───── */
  var rv = $$('.rv');
  if (rv.length && 'IntersectionObserver' in window && !reducir) {
    var obs = new IntersectionObserver(function (es) {
      es.forEach(function (e) {
        if (e.isIntersecting) { e.target.classList.add('in'); contar(e.target); obs.unobserve(e.target); }
      });
    }, { threshold: 0.12, rootMargin: '0px 0px -40px 0px' });
    rv.forEach(function (el) { obs.observe(el); });
  } else {
    rv.forEach(function (el) { el.classList.add('in'); });
  }

  /* ───── Números que suben hasta su valor ───── */
  function contar(raiz) {
    if (reducir) return;
    $$('[data-count]', raiz).forEach(function (el) {
      var fin = parseInt(el.dataset.count, 10);
      if (isNaN(fin) || el.dataset.hecho) return;
      el.dataset.hecho = '1';
      var t0 = null, dur = 900 + fin * 8;
      el.textContent = '0';
      requestAnimationFrame(function paso(t) {
        if (t0 === null) t0 = t;
        var k = Math.min((t - t0) / dur, 1);
        el.textContent = Math.round(fin * (1 - Math.pow(1 - k, 3)));
        if (k < 1) requestAnimationFrame(paso); else el.textContent = fin;
      });
    });
  }

  /* ───── Pestañas por categoría ───── */
  function initTabs(tabs) {
    var group = tabs.dataset.group, btns = $$('button', tabs);
    if (!group || !btns.length) return;
    function select(b, scroll) {
      btns.forEach(function (x) { x.setAttribute('aria-selected', x === b ? 'true' : 'false'); });
      if (scroll) tabs.scrollTo({ left: b.offsetLeft - (tabs.clientWidth - b.offsetWidth) / 2, behavior: 'smooth' });
      $$('.pane[data-group="' + group + '"]').forEach(function (p) {
        var activo = p.dataset.key === b.dataset.key;
        p.hidden = !activo;
        if (activo && scroll) {
          /* rearma la animación de la tabla/lista al cambiar de categoría */
          $$('.rv', p).forEach(function (el) { el.classList.remove('in'); void el.offsetWidth; el.classList.add('in'); });
          $$('[data-count]', p).forEach(function (el) { delete el.dataset.hecho; });
          contar(p);
        }
      });
    }
    btns.forEach(function (b) { b.addEventListener('click', function () { select(b, true); }); });
    select(btns.filter(function (b) { return b.getAttribute('aria-selected') === 'true'; })[0] || btns[0], false);
  }
  $$('.tabs[data-group]').forEach(initTabs);

  /* ───── Carrusel de clubes: circular. Cada card se ubica por su distancia con la activa (-3…+3);
     al girar, la que sale por un extremo reaparece por el otro ya oculta, sin cruzar la pantalla. ───── */
  var car = $('#car');
  if (car) {
    var slides = $$('.club', car), nClubes = slides.length, act = 0, half = Math.floor(nClubes / 2), previo = [];
    var pausado = false, timer = null, arrastro = false, x0 = null;
    var dist = function (i) { return ((i - act + nClubes + half) % nClubes) - half; };
    var pintar = function (inicial) {
      slides.forEach(function (s, i) {
        var d = dist(i), a = Math.abs(d);
        var salto = inicial || (previo[i] !== undefined && Math.abs(d - previo[i]) > nClubes / 2);
        if (salto) s.classList.add('no-t');
        s.style.setProperty('--d', d);
        s.dataset.a = a <= 3 ? String(a) : 'x';
        s.setAttribute('aria-hidden', a === 0 ? 'false' : 'true');
        var enlace = $('a', s); if (enlace) enlace.tabIndex = a === 0 ? 0 : -1;
        if (salto) { void s.offsetWidth; s.classList.remove('no-t'); }
        previo[i] = d;
      });
    };
    var mover = function (dir) { if (nClubes < 2) return; act = (act + dir + nClubes) % nClubes; pintar(false); };
    pintar(true);
    requestAnimationFrame(function () { car.classList.add('ready'); });

    $$('.car-btn').forEach(function (b) { b.addEventListener('click', function () { mover(parseInt(b.dataset.dir, 10)); }); });
    car.addEventListener('keydown', function (e) {
      if (e.key === 'ArrowRight') { mover(1); e.preventDefault(); }
      if (e.key === 'ArrowLeft') { mover(-1); e.preventDefault(); }
    });
    /* arrastrar / deslizar: un gesto = un paso */
    car.addEventListener('pointerdown', function (e) { x0 = e.clientX; arrastro = false; pausado = true; });
    var soltar = function (e) {
      if (x0 === null) return;
      var dx = e.clientX - x0; x0 = null;
      if (Math.abs(dx) > 40) { arrastro = true; mover(dx < 0 ? 1 : -1); }
      setTimeout(function () { pausado = false; }, 3500);
    };
    car.addEventListener('pointerup', soltar);
    car.addEventListener('pointercancel', soltar);
    /* tocar una card lateral la trae al centro */
    slides.forEach(function (s, i) {
      s.addEventListener('click', function (e) {
        var d = dist(i);
        if (d === 0 || arrastro) { if (arrastro) e.preventDefault(); return; }
        e.preventDefault();
        if (Math.abs(d) === 1) mover(d); else { act = i; pintar(false); }
      });
    });

    if (!reducir && nClubes > 1) {
      var arrancar = function () { clearInterval(timer); timer = setInterval(function () { if (!pausado && !document.hidden) mover(1); }, 3600); };
      car.addEventListener('mouseenter', function () { pausado = true; });
      car.addEventListener('mouseleave', function () { pausado = false; });
      car.addEventListener('focusin', function () { pausado = true; });
      car.addEventListener('focusout', function () { pausado = false; });
      if ('IntersectionObserver' in window) {
        new IntersectionObserver(function (es) { es[0].isIntersecting ? arrancar() : clearInterval(timer); }).observe(car);
      } else { arrancar(); }
    }
  }

  /* ───── Cards apiladas del hero: la del frente sale y pasa al fondo ───── */
  var stack = $('#stack');
  if (stack) {
    var cards = $$('.rcard', stack), nCards = cards.length, frente = 0, pausaStack = false;
    var colocar = function (c, idx) { c.dataset.pos = String((idx - frente + nCards) % nCards); };
    cards.forEach(function (c, i) { colocar(c, i); });
    var siguiente = function () {
      if (nCards < 2) return;
      var sale = cards[frente];
      sale.classList.add('leaving');
      setTimeout(function () {
        frente = (frente + 1) % nCards;
        sale.classList.add('no-t');
        sale.classList.remove('leaving');
        cards.forEach(function (c, i) { colocar(c, i); });
        void sale.offsetWidth;
        sale.classList.remove('no-t');
      }, 480);
    };
    if (!reducir && nCards > 1) {
      ['mouseenter', 'focusin', 'touchstart'].forEach(function (ev) { stack.addEventListener(ev, function () { pausaStack = true; }, { passive: true }); });
      ['mouseleave', 'focusout'].forEach(function (ev) { stack.addEventListener(ev, function () { pausaStack = false; }); });
      stack.addEventListener('touchend', function () { setTimeout(function () { pausaStack = false; }, 2500); }, { passive: true });
      stack.addEventListener('click', siguiente);
      setInterval(function () { if (!pausaStack && !document.hidden) siguiente(); }, 3200);
    }
  }

  /* ───── Avisos que se cierran solos ───── */
  $$('.flash').forEach(function (f) {
    setTimeout(function () { f.classList.add('out'); setTimeout(function () { f.remove(); }, 500); }, 4200);
  });

  /* ───── Formularios de acceso: ver/ocultar contraseña y coincidencia ───── */
  $$('.eye').forEach(function (b) {
    b.addEventListener('click', function () {
      var input = document.getElementById(b.dataset.target);
      if (!input) return;
      var oculto = input.type === 'password';
      input.type = oculto ? 'text' : 'password';
      b.setAttribute('aria-label', oculto ? 'Ocultar contraseña' : 'Mostrar contraseña');
    });
  });
})();

/* Título del inicio: muestra el número de la última fecha jugada de la categoría activa */
(function () {
  document.addEventListener('click', function (e) {
    var b = e.target.closest && e.target.closest('[data-group="fixture"] button[data-jornada], [data-group="fecha"] button[data-jornada]');
    if (!b || !b.dataset.jornada) return;
    document.querySelectorAll('[data-fecha-actual]').forEach(function (el) { el.textContent = b.dataset.jornada; });
  });
})();
