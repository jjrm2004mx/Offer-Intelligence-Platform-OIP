// Isla de JavaScript de los enlaces de búsqueda (DEC-337, DEC-391): los que llevan
// data-flotante se abren en una ventana flotante junto al tablero. Google y Amazon no dejan
// mostrarse dentro de otra página, así que es una ventana del navegador. Sin este archivo, en
// un teléfono o si el navegador la bloquea, el enlace abre una pestaña, como siempre.
(() => {
  "use strict";
  const conRaton = window.matchMedia("(hover: hover) and (pointer: fine)");

  const medidas = () => {
    const { availWidth, availHeight, availLeft = 0, availTop = 0 } = window.screen;
    const ancho = Math.min(1000, Math.round(availWidth * 0.6));
    const alto = Math.min(860, Math.round(availHeight * 0.85));
    const izquierda = availLeft + availWidth - ancho - 24;
    const arriba = availTop + Math.round((availHeight - alto) / 2);
    return `popup=yes,width=${ancho},height=${alto},left=${izquierda},top=${arriba}`;
  };

  document.addEventListener("click", (evento) => {
    const enlace = evento.target.closest?.("a[data-flotante]");
    if (!enlace || evento.defaultPrevented || !conRaton.matches) return;
    // Con una tecla (Ctrl, Mayús, ⌘) la persona ya eligió cómo abrirlo.
    if (evento.ctrlKey || evento.metaKey || evento.shiftKey || evento.altKey) return;
    const abierta = window.open("about:blank", "_blank", medidas());
    if (!abierta) return;
    evento.preventDefault();
    // El sitio no puede tocar el tablero (como rel="noopener"); a cambio, el tablero tampoco
    // puede cerrar ni reusar esa ventana: cada búsqueda abre la suya.
    abierta.opener = null;
    abierta.location.replace(enlace.href);
    abierta.focus();
  });
})();
