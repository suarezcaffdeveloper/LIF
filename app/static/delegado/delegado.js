/* Pantalla del partido del delegado (celular, en la cancha).
 *
 * - Los goles se mandan por una cola con reintento: si se corta la señal, el gol queda guardado
 *   en el celular (localStorage) y se reenvía solo. Cada toque lleva un `token`, así un reintento
 *   no duplica el gol en el servidor.
 * - El marcador se refresca cada 8 s para ver lo que cargan otros delegados.
 * - Anular, cambiar goleador, iniciar y finalizar necesitan conexión y esperan la respuesta.
 */
(function () {
  "use strict";

  var root = document.getElementById("dg-app");
  if (!root) return;
  var PID = root.dataset.partido;
  var URL_ESTADO = root.dataset.urlEstado;
  var URL_PANEL = root.dataset.urlPanel;
  var BASE = "/api/delegado";
  var CLAVE_COLA = "dg_cola_" + PID;
  var esc = window.escHtml;

  var S = null;                       // último estado del partido que mandó el servidor
  var jugadores = { local: [], visitante: [] };
  var cola = leerCola();              // goles todavía no confirmados por el servidor
  var enviando = false;
  var ocupado = false;                // una acción que espera respuesta está en curso
  var sinRed = false;
  var sesionVencida = false;
  var firma = "";
  var timerCola = null;
  var enPregunta = null;              // gol de la cola frenado porque parece repetido (espera decisión)
  var conocidos = null;               // ids de goles ya vistos (para avisar los que cargó el otro delegado)
  var SEG_DUP = 20;                   // igual que SEGUNDOS_DUPLICADO del servidor

  /* ---------------------------------------------------------- utilidades */
  function leerCola() {
    try { return JSON.parse(localStorage.getItem(CLAVE_COLA) || "[]") || []; } catch (e) { return []; }
  }
  function guardarCola() {
    try {
      if (cola.length) localStorage.setItem(CLAVE_COLA, JSON.stringify(cola));
      else localStorage.removeItem(CLAVE_COLA);
    } catch (e) { /* sin almacenamiento: queda solo en memoria */ }
  }
  function token() {
    var a = new Uint8Array(12);
    if (window.crypto && crypto.getRandomValues) crypto.getRandomValues(a);
    else for (var i = 0; i < a.length; i++) a[i] = Math.floor(Math.random() * 256);
    var s = "";
    for (var j = 0; j < a.length; j++) s += ("0" + a[j].toString(16)).slice(-2);
    return "t" + s + Date.now().toString(36);
  }
  function hora(iso) {
    if (!iso) return "";
    var d = new Date(iso);
    return isNaN(d) ? "" : d.toLocaleTimeString("es-AR", { hour: "2-digit", minute: "2-digit" });
  }
  function aviso(texto, error) {
    if (window.ElTablonAdmin) window.ElTablonAdmin.aviso(error ? "danger" : "success", texto, error ? 5000 : 2500);
  }
  function ico(n) {
    var d = {
      balon: '<circle cx="12" cy="12" r="9"/><path d="M12 8l3.5 2.5-1.3 4h-4.4l-1.3-4z"/><path d="M12 3v5M20 9.5l-4.5 1M17.5 19l-3.3-4.5M6.5 19l3.3-4.5M4 9.5l4.5 1"/>',
      mas: '<path d="M12 5v14M5 12h14"/>',
      play: '<path d="M7 5l12 7-12 7z"/>',
      reloj: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
      alerta: '<path d="M12 4l9 16H3z"/><path d="M12 10v4M12 17.5v.01"/>',
      sigue: '<path d="M9 6l6 6-6 6"/>',
      cerrar: '<path d="M6 6l12 12M18 6L6 18"/>'
    }[n];
    return '<svg class="dg-i" viewBox="0 0 24 24" aria-hidden="true">' + d + "</svg>";
  }
  function vibrar() { if (navigator.vibrate) navigator.vibrate(30); }

  function pedir(url, metodo, cuerpo) {
    var opts = { method: metodo, credentials: "same-origin", headers: {} };
    if (cuerpo !== undefined) {
      opts.headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(cuerpo);
    }
    return fetch(url, opts).then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (j) { return { status: r.status, body: j }; });
    });
  }

  function aplicar(partido, desdeRefresco) {
    var ids = {};
    partido.eventos.forEach(function (e) { ids[e.id] = e; });
    if (conocidos && desdeRefresco) {
      partido.eventos.forEach(function (e) {
        if (!conocidos[e.id]) {
          var eq = e.lado === "local" ? partido.local : partido.visitante;
          aviso((e.tipo === "gol_contra" ? "Gol en contra" : "Gol de " + eq.nombre) + (e.jugador ? " · " + e.jugador : "") +
                (e.cargado_por ? " (cargado por " + e.cargado_por + ")" : ""), false);
        }
      });
    }
    conocidos = ids;
    // El plantel solo viene en la primera carga: se conserva.
    if (S && S.local && S.local.jugadores && !partido.local.jugadores) {
      partido.local.jugadores = S.local.jugadores;
      partido.visitante.jugadores = S.visitante.jugadores;
    }
    S = partido;
    if (S.local.jugadores) jugadores = { local: S.local.jugadores, visitante: S.visitante.jugadores };
  }

  /* ---------------------------------------------------------- cola de goles */
  function lado_que_suma(item) {
    if (item.k === "gol") return item.lado;
    return item.lado === "local" ? "visitante" : "local";
  }
  function pendientes(lado) {
    var n = 0;
    cola.forEach(function (it) { if (it !== enPregunta && lado_que_suma(it) === lado) n++; });
    return n;
  }
  function encolar(tipo, lado, jugadorId) {
    var item = { k: tipo, lado: lado, jugador_id: jugadorId, token: token(), ts: Date.now() };
    cola.push(item);
    guardarCola();
    vibrar();
    var previo = repetidoLocal(item);
    if (previo) {   // ya se ve en pantalla: preguntar sin esperar al servidor
      enPregunta = item;
      item.info = { tipo: previo.tipo, jugador: previo.jugador, cargado_por: previo.cargado_por,
                    hace_segundos: Math.round((Date.now() - new Date(previo.hora).getTime()) / 1000) };
      preguntarRepetido(item, item.info);
    }
    render();
    procesarCola();
  }
  function programarReintento(ms) {
    clearTimeout(timerCola);
    timerCola = setTimeout(procesarCola, ms);
  }
  // ¿Ya hay un gol igual (mismo equipo y goleador) cargado hace instantes? Devuelve ese gol o null.
  function repetidoLocal(item) {
    var suma = lado_que_suma(item);
    var t = item.ts || Date.now();
    var hallado = null;
    (S ? S.eventos : []).forEach(function (e) {
      if (e.tipo !== item.k || e.lado !== suma || (e.jugador_id || null) !== (item.jugador_id || null)) return;
      var cuando = e.hora ? new Date(e.hora).getTime() : 0;
      if (cuando && Math.abs(t - cuando) <= SEG_DUP * 1000) hallado = e;
    });
    return hallado;
  }

  function preguntarRepetido(item, info) {
    var quien = info.cargado_por ? " (lo cargó " + esc(info.cargado_por) + ")" : "";
    var que = info.tipo === "gol_contra" ? "un gol en contra" : "un gol de " + esc(info.jugador || "Sin identificar");
    var seg = Math.max(0, info.hace_segundos);
    abrirHoja("¿Es el mismo gol?");
    hojaCuerpo.innerHTML = "<p>Hace " + seg + " s ya se cargó " + que + quien + ". Si es el mismo, no lo cargues otra vez.</p>" +
      '<div class="dg-sec"><button type="button" class="ad-btn" id="dg-mismo">Es el mismo, descartar</button>' +
      '<button type="button" class="ad-btn ad-btn-primario" id="dg-otro">Es otro gol, cargarlo</button></div>';
    document.getElementById("dg-mismo").onclick = function () {
      cerrarHoja(); quitarDeCola(item); aviso("Gol descartado: ya estaba cargado.", false);
    };
    document.getElementById("dg-otro").onclick = function () {
      cerrarHoja(); item.confirmar = true; enPregunta = null; render(); procesarCola();
    };
  }
  function quitarDeCola(item) {
    var i = cola.indexOf(item);
    if (i !== -1) cola.splice(i, 1);
    guardarCola();
    if (enPregunta === item) enPregunta = null;
    render();
    procesarCola();
  }

  function procesarCola() {
    if (enviando || !cola.length || sesionVencida || enPregunta) return;
    enviando = true;
    var item = cola[0];
    pedir(BASE + "/partido/" + PID + "/" + item.k, "POST",
          { lado: item.lado, jugador_id: item.jugador_id, token: item.token, ts: item.ts,
            confirmar_duplicado: item.confirmar === true })
      .then(function (r) {
        sinRed = false;
        if (r.status === 401) { sesionVencida = true; return; }
        if (r.status === 200 || r.status === 201) {
          cola.shift(); guardarCola();
          if (r.body.partido) aplicar(r.body.partido);
          return;
        }
        if (r.status >= 500 || r.status === 429) { programarReintento(5000); return; }
        if (r.status === 409 && r.body && r.body.duplicado) {
          // Parece repetido: no se descarta solo, decide el delegado.
          enPregunta = item;
          var info = r.body.evento || {};
          item.info = info;
          preguntarRepetido(item, info);
          return;
        }
        // 4xx: el servidor lo rechazó (partido cerrado, jugador inválido...). Reintentar no sirve.
        cola.shift(); guardarCola();
        aviso((r.body && r.body.message) || "No se pudo cargar el gol.", true);
        refrescar();
      })
      .catch(function () { sinRed = true; programarReintento(4000); })
      .then(function () {
        enviando = false;
        render();
        if (cola.length && !sinRed && !sesionVencida) procesarCola();
      });
  }

  /* ---------------------------------------------------------- acciones con respuesta */
  function accion(url, cuerpo, mensajeOk) {
    if (ocupado) return Promise.resolve(null);
    ocupado = true;
    render();
    return pedir(url, "POST", cuerpo === undefined ? {} : cuerpo)
      .then(function (r) {
        if (r.status === 401) { sesionVencida = true; return r; }
        if (r.body && r.body.partido) aplicar(r.body.partido);
        if (r.body && r.body.success) { if (mensajeOk) aviso(r.body.message || mensajeOk); }
        return r;
      })
      .catch(function () {
        aviso("Sin conexión. Probá de nuevo cuando tengas señal.", true);
        return null;
      })
      .then(function (r) { ocupado = false; render(); return r; });
  }
  function errorDe(r) {
    return (r && r.body && r.body.message) || "No se pudo completar la acción.";
  }

  function refrescar(conPlantel) {
    return pedir(URL_ESTADO + (conPlantel ? "?jugadores=1" : ""), "GET")
      .then(function (r) {
        sinRed = false;
        if (r.status === 401) { sesionVencida = true; render(); return; }
        if (r.status === 200 && r.body.partido) { aplicar(r.body.partido, !conPlantel); render(); return; }
        if (r.status === 400 || r.status === 404) { location.href = URL_PANEL; }
      })
      .catch(function () { sinRed = true; render(); });
  }

  /* ---------------------------------------------------------- hojas (bottom sheets) */
  var hoja = document.getElementById("dg-sheet");
  var hojaTitulo = document.getElementById("dg-sheet-titulo");
  var hojaCuerpo = document.getElementById("dg-sheet-cuerpo");
  function abrirHoja(titulo) {
    hojaTitulo.textContent = titulo;
    hoja.hidden = false;
    document.body.style.overflow = "hidden";
  }
  function cerrarHoja() {
    hoja.hidden = true;
    hojaCuerpo.innerHTML = "";
    hojaCuerpo.onclick = null;
    document.body.style.overflow = "";
  }
  hoja.addEventListener("click", function (e) {
    if (e.target.closest("[data-cerrar]")) cerrarHoja();
  });
  document.addEventListener("keydown", function (e) { if (e.key === "Escape" && !hoja.hidden) cerrarHoja(); });

  // opts: { sinIdentificar: bool, enContra: "texto" | null }. Devuelve: null (sin identificar), "gc" (en contra) o el id.
  function elegirJugador(titulo, lista, alElegir, opts, nombreEquipo) {
    opts = opts || {};
    abrirHoja(titulo);
    var html = "";
    if (opts.sinIdentificar || opts.enContra) {
      html += '<div class="dg-opc">';
      if (opts.sinIdentificar) html += '<button type="button" class="dg-op" data-j="">Sin identificar<small>Lo completo después</small></button>';
      if (opts.enContra) html += '<button type="button" class="dg-op" data-j="gc">Gol en contra<small>' + esc(opts.enContra) + "</small></button>";
      html += "</div>";
    }
    html += '<h3 class="dg-sub">Jugadores de ' + esc(nombreEquipo) + "</h3>" +
            '<input class="dg-buscar" type="search" id="dg-q" placeholder="Buscar jugador…" autocomplete="off" enterkeyhint="search">' +
            '<div id="dg-jugs"></div>';
    hojaCuerpo.innerHTML = html;
    var cont = document.getElementById("dg-jugs");
    function pintar(q) {
      q = (q || "").trim().toLowerCase();
      var filas = lista.filter(function (j) { return !q || j.nombre.toLowerCase().indexOf(q) !== -1; });
      cont.innerHTML = filas.length
        ? filas.map(function (j) { return '<button type="button" class="dg-jug" data-j="' + j.id + '"><span>' + esc(j.nombre) + "</span>" + ico("sigue") + "</button>"; }).join("")
        : '<p class="dg-jug-vacio">' + (lista.length ? "Ningún jugador coincide." : "Este equipo no tiene jugadores cargados.") + "</p>";
    }
    pintar("");
    document.getElementById("dg-q").addEventListener("input", function (e) { pintar(e.target.value); });
    hojaCuerpo.onclick = function (e) {
      var b = e.target.closest("[data-j]");
      if (!b) return;
      var v = b.getAttribute("data-j");
      cerrarHoja();
      alElegir(v === "" ? null : v === "gc" ? "gc" : parseInt(v, 10));
    };
  }

  function confirmar(titulo, texto, etiqueta, clase, alConfirmar) {
    abrirHoja(titulo);
    hojaCuerpo.innerHTML = '<p>' + texto + '</p><div class="dg-sec">' +
      '<button type="button" class="ad-btn" data-cerrar>Volver</button>' +
      '<button type="button" class="ad-btn ' + clase + '" id="dg-ok">' + esc(etiqueta) + "</button></div>";
    document.getElementById("dg-ok").onclick = function () { cerrarHoja(); alConfirmar(); };
  }

  /* ---------------------------------------------------------- flujo de cada botón */
  function equipo(lado) { return lado === "local" ? S.local : S.visitante; }
  function rival(lado) { return lado === "local" ? "visitante" : "local"; }

  // Gol de un equipo: el jugador que lo hizo, "sin identificar" o gol en contra del rival.
  // Un gol en contra no identifica a nadie: se manda como gol_contra del lado rival (suma para este equipo).
  function pedirGol(lado) {
    var eq = equipo(lado);
    refrescar(false);  // por si el otro delegado cargó algo hace instantes
    elegirJugador("Gol de " + eq.nombre, jugadores[lado] || [], function (v) {
      if (v === "gc") encolar("gol_contra", rival(lado), null);
      else encolar("gol", lado, v);
    }, { sinIdentificar: true, enContra: "Lo hizo un jugador de " + equipo(rival(lado)).nombre }, eq.nombre);
  }

  function cambiarAutor(eventoId) {
    var ev = S.eventos.filter(function (e) { return e.id === eventoId; })[0];
    if (!ev || ev.tipo !== "gol") return;
    elegirJugador("¿Quién hizo el gol?", jugadores[ev.lado] || [], function (jid) {
      accion(BASE + "/evento/" + eventoId + "/autor", { jugador_id: jid }).then(function (r) {
        if (r && !r.body.success && r.status !== 401) aviso(errorDe(r), true);
      });
    }, {}, equipo(ev.lado).nombre);
  }

  function anularGol(eventoId) {
    confirmar("¿Anular este gol?", "El gol deja de sumar al marcador. Queda registrado como anulado.", "Sí, anular", "ad-btn-peligro", function () {
      accion(BASE + "/evento/" + eventoId + "/anular", {}, "Gol anulado").then(function (r) {
        if (r && !r.body.success && r.status !== 401) aviso(errorDe(r), true);
      });
    });
  }

  function iniciar() {
    accion(BASE + "/partido/" + PID + "/iniciar", {}, "Partido iniciado").then(function (r) {
      if (r && !r.body.success && r.status !== 401) aviso(errorDe(r), true);
    });
  }
  function cancelarInicio() {
    confirmar("¿Cancelar el inicio?", "El partido vuelve a quedar sin empezar y deja de verse en la portada.", "Sí, cancelar", "ad-btn-peligro", function () {
      accion(BASE + "/partido/" + PID + "/deshacer_inicio", {}, "Inicio cancelado").then(function (r) {
        if (r && !r.body.success && r.status !== 401) aviso(errorDe(r), true);
      });
    });
  }

  function finalizar() {
    if (cola.length) { aviso("Esperá: hay goles sin enviar todavía.", true); return; }
    if (S.sin_autor > 0) {
      aviso("Hay " + S.sin_autor + " gol" + (S.sin_autor > 1 ? "es" : "") + " sin goleador. Elegilo antes de finalizar.", true);
      return;
    }
    var resumen = esc(S.local.nombre) + " <b>" + S.local.goles + " - " + S.visitante.goles + "</b> " + esc(S.visitante.nombre);
    confirmar("¿Finalizar el partido?",
      "Resultado final: " + resumen + ".<br>Se actualizan la tabla, los goleadores y el fixture. Después ya no se puede editar desde acá.",
      "Sí, finalizar", "ad-btn-primario", function () { enviarCierre(null); });
  }

  function enviarCierre(penales) {
    accion(BASE + "/partido/" + PID + "/finalizar", penales ? { penales: penales } : {}).then(function (r) {
      if (!r || r.status === 401) return;
      if (r.body && r.body.success) { aviso("Partido finalizado"); return; }
      if (r.body && r.body.requiere_penales) { pedirPenales(r.body.message); return; }
      aviso(errorDe(r), true);
    });
  }

  function pedirPenales(mensaje) {
    abrirHoja("Definición por penales");
    hojaCuerpo.innerHTML =
      "<p>" + esc(mensaje || "El partido se define por penales.") + "</p>" +
      '<div class="dg-pen"><div><label for="dg-pl">' + esc(S.local.nombre) + '</label><input id="dg-pl" type="number" inputmode="numeric" min="0" max="99" pattern="[0-9]*"></div>' +
      '<div><label for="dg-pv">' + esc(S.visitante.nombre) + '</label><input id="dg-pv" type="number" inputmode="numeric" min="0" max="99" pattern="[0-9]*"></div></div>' +
      '<div class="dg-sec"><button type="button" class="ad-btn" data-cerrar>Volver</button>' +
      '<button type="button" class="ad-btn ad-btn-primario" id="dg-ok">Finalizar</button></div>';
    document.getElementById("dg-ok").onclick = function () {
      var l = document.getElementById("dg-pl").value, v = document.getElementById("dg-pv").value;
      if (l === "" || v === "") { aviso("Cargá los penales de los dos equipos.", true); return; }
      if (parseInt(l, 10) === parseInt(v, 10)) { aviso("Los penales no pueden terminar empatados.", true); return; }
      cerrarHoja();
      enviarCierre({ local: parseInt(l, 10), visitante: parseInt(v, 10) });
    };
  }

  /* ---------------------------------------------------------- dibujo */
  function filaEvento(ev, editable) {
    var eq = ev.lado === "local" ? S.local : S.visitante;
    var enContra = ev.tipo === "gol_contra";
    var texto, sub;
    if (enContra) {
      texto = "Gol en contra" + (ev.jugador ? " · " + esc(ev.jugador) : "");
      sub = "Suma para " + esc(eq.nombre);
    } else {
      texto = ev.jugador ? esc(ev.jugador) : '<span class="sinautor">Sin identificar</span>';
      sub = "Gol de " + esc(eq.nombre);
    }
    var h = hora(ev.hora);
    var acc = "";
    if (editable) {
      acc = '<div class="dg-ev-acc">' +
            (enContra ? "" : '<button type="button" data-act="autor" data-id="' + ev.id + '">' + (ev.jugador ? "Cambiar jugador" : "Elegir jugador") + "</button>") +
            '<button type="button" class="anular" data-act="anular" data-id="' + ev.id + '">Anular</button></div>';
    }
    return '<li class="dg-ev ' + (ev.lado === "visitante" ? "visit" : "") + '"><div class="dg-ev-cab"><span class="ico">' + ico("balon") + "</span>" +
           "<div><b>" + texto + "</b><small>" + sub + "</small></div>" + (h ? '<span class="dg-ev-hora">' + h + "</span>" : "<span></span>") + "</div>" + acc + "</li>";
  }

  function filaPendiente(it) {
    var eq = equipo(lado_que_suma(it));
    var nombre = null;
    (jugadores[it.lado] || []).forEach(function (j) { if (j.id === it.jugador_id) nombre = j.nombre; });
    var titulo = it.k === "gol_contra" ? "Gol en contra" : (nombre ? esc(nombre) : "Sin identificar");
    return '<li class="dg-ev pendiente ' + (lado_que_suma(it) === "visitante" ? "visit" : "") + '"><div class="dg-ev-cab"><span class="ico">' + ico("reloj") + "</span>" +
           "<div><b>" + titulo + "</b><small>Gol de " + esc(eq.nombre) + " · enviando…</small></div><span></span></div></li>";
  }

  function render() {
    if (!S) return;
    var fin = S.estado === "finalizado";
    var vivo = S.estado === "en_juego";
    var pl = pendientes("local"), pv = pendientes("visitante");
    var gl = S.local.goles + pl, gv = S.visitante.goles + pv;

    var h = '<section class="dg-marcador" aria-label="Marcador">' +
            '<div class="dg-mtop"><span class="dg-cat">' + esc(S.categoria) + '</span>' +
            '<span class="dg-estado ' + (vivo ? "vivo" : "") + '">' + (fin ? "FINALIZADO" : vivo ? "EN JUEGO" : "SIN EMPEZAR") + "</span></div>" +
            '<div class="dg-mrow">' +
            '<div class="dg-eq"><img src="' + esc(S.local.escudo) + '" alt="" onerror="this.onerror=null;this.src=\'/static/escudos/predeterminada.png\'"><span>' + esc(S.local.nombre) + "</span></div>" +
            '<div class="dg-goles" aria-live="polite"><span class="' + (pl ? "pend" : "") + '">' + gl + "</span><i>-</i><span class=\"" + (pv ? "pend" : "") + '">' + gv + "</span></div>" +
            '<div class="dg-eq"><img src="' + esc(S.visitante.escudo) + '" alt="" onerror="this.onerror=null;this.src=\'/static/escudos/predeterminada.png\'"><span>' + esc(S.visitante.nombre) + "</span></div></div>" +
            '<div class="dg-meta">' + esc(S.fase) + (S.hora ? " · " + esc(S.hora) + " hs" : "") + "</div></section>";

    if (sesionVencida) {
      h += '<div class="dg-aviso err">' + ico("alerta") + '<span>Se cerró tu sesión. Los goles pendientes quedan guardados en este celular. ' +
           '<a href="/login">Volver a iniciar sesión</a></span></div>';
    } else if (enPregunta) {
      h += '<div class="dg-aviso warn">' + ico("alerta") + '<span>Hay un gol que parece repetido y falta confirmar. ' +
           '<a href="#" data-act="resolver-dup">Revisar</a></span></div>';
    } else if (cola.length) {
      h += '<div class="dg-aviso warn">' + ico("reloj") + "<span>" + cola.length + " gol" + (cola.length > 1 ? "es" : "") + " sin enviar" +
           (sinRed ? ": sin señal. Se reintenta solo." : "…") + "</span></div>";
    } else if (sinRed) {
      h += '<div class="dg-aviso warn">' + ico("alerta") + "<span>Sin señal. Lo que ves puede estar desactualizado.</span></div>";
    }

    if (fin) {
      h += '<div class="dg-aviso warn">' + ico("alerta") + "<span>Partido finalizado. Si hay algún error, avisale al administrador.</span></div>";
    } else if (!vivo) {
      h += '<button type="button" class="ad-btn ad-btn-primario dg-grande" data-act="iniciar"' + (ocupado ? " disabled" : "") + ">" + ico("play") + "Iniciar partido</button>";
    } else {
      h += '<div class="dg-acciones">' +
           '<button type="button" class="dg-gol" data-act="gol" data-lado="local"><small>' + esc(S.local.nombre) + "</small><b>" + ico("mas") + "GOL</b></button>" +
           '<button type="button" class="dg-gol" data-act="gol" data-lado="visitante"><small>' + esc(S.visitante.nombre) + "</small><b>" + ico("mas") + "GOL</b></button></div>";
      if (S.sin_autor > 0) {
        h += '<div class="dg-aviso warn">' + ico("alerta") + "<span>" + S.sin_autor + " gol" + (S.sin_autor > 1 ? "es" : "") +
             " sin goleador. Tocá “Elegir jugador” en el gol para completarlo antes de finalizar.</span></div>";
      }
    }

    if (S.eventos.length || cola.length) {
      h += '<h2 class="dg-h2"><span>Goles</span><span>' + (S.eventos.length + cola.length) + "</span></h2><ul class=\"dg-lista\">";
      cola.slice().reverse().forEach(function (it) { h += filaPendiente(it); });
      S.eventos.slice().reverse().forEach(function (ev) { h += filaEvento(ev, vivo && !ocupado); });
      h += "</ul>";
    } else if (vivo) {
      h += '<p class="dg-vacio" style="text-align:center;margin:6px 0">Todavía no hay goles.</p>';
      h += '<div class="dg-sec"><button type="button" class="ad-btn" data-act="cancelar-inicio">Cancelar inicio</button></div>';
    }

    if (vivo) {
      h += '<div class="dg-fin"><button type="button" class="dg-final" data-act="finalizar"' + (ocupado ? " disabled" : "") + ">Finalizar partido</button></div>";
    }

    var nueva = h;
    if (nueva === firma) return;
    firma = nueva;
    root.innerHTML = h;
  }

  root.addEventListener("click", function (e) {
    var b = e.target.closest("[data-act]");
    if (!b || !S || ocupado) return;
    var act = b.getAttribute("data-act");
    var lado = b.getAttribute("data-lado");
    var id = parseInt(b.getAttribute("data-id"), 10);
    if (act === "gol") pedirGol(lado);
    else if (act === "autor") cambiarAutor(id);
    else if (act === "anular") anularGol(id);
    else if (act === "iniciar") iniciar();
    else if (act === "cancelar-inicio") cancelarInicio();
    else if (act === "finalizar") finalizar();
    else if (act === "resolver-dup" && enPregunta) { e.preventDefault(); preguntarRepetido(enPregunta, enPregunta.info || {}); }
  });

  /* ---------------------------------------------------------- arranque */
  refrescar(true).then(function () { if (cola.length) procesarCola(); });
  setInterval(function () {
    if (document.hidden || ocupado || !hoja.hidden) return;
    refrescar(false);
  }, 3000);
  window.addEventListener("online", function () { sinRed = false; procesarCola(); refrescar(false); });
  document.addEventListener("visibilitychange", function () { if (!document.hidden) { refrescar(false); procesarCola(); } });
})();
