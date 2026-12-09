"""Limitador de intentos fallidos en memoria (login y registro).

Cuenta solo los fallos dentro de una ventana deslizante. Un acierto borra el contador
de esa clave. Está pensado para un proceso de gunicorn con hilos (como el despliegue
actual); con varios procesos cada uno lleva su propia cuenta, así que el tope real
sería N veces mayor, lo cual sigue frenando la fuerza bruta.
"""
import time
from threading import Lock

MAX_CLAVES = 10000


class LimitadorIntentos:
    def __init__(self, maximo, ventana_segundos):
        self.maximo = maximo
        self.ventana = ventana_segundos
        self._fallos = {}
        self._lock = Lock()

    def _vigentes(self, clave, ahora):
        marcas = [t for t in self._fallos.get(clave, ()) if ahora - t < self.ventana]
        if marcas:
            self._fallos[clave] = marcas
        else:
            self._fallos.pop(clave, None)
        return marcas

    def segundos_de_espera(self, clave):
        """0 si puede intentar; si no, segundos hasta que se libere un intento."""
        ahora = time.monotonic()
        with self._lock:
            marcas = self._vigentes(clave, ahora)
            if len(marcas) < self.maximo:
                return 0
            return max(1, int(self.ventana - (ahora - marcas[0])) + 1)

    def registrar_fallo(self, clave):
        ahora = time.monotonic()
        with self._lock:
            if len(self._fallos) > MAX_CLAVES:  # tope de memoria: descarta lo vencido
                for k in list(self._fallos):
                    self._vigentes(k, ahora)
                if len(self._fallos) > MAX_CLAVES:
                    self._fallos.clear()
            self._vigentes(clave, ahora)
            self._fallos.setdefault(clave, []).append(ahora)

    def olvidar(self, clave):
        with self._lock:
            self._fallos.pop(clave, None)

    def reiniciar(self):
        with self._lock:
            self._fallos.clear()
