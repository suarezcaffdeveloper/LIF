from ..database.db import db
from werkzeug.security import generate_password_hash, check_password_hash
from sqlalchemy import CheckConstraint, UniqueConstraint, Index, event, func
import datetime

class Club(db.Model):
    __tablename__ = 'club'

    id = db.Column(db.Integer, primary_key=True)
    nombre = db.Column(db.String(150), nullable=False, unique=True)
    localidad = db.Column(db.String(120), nullable=True)
    escudo_url = db.Column(db.String(300), nullable=True)
    # False = dado de baja (no participa de la temporada): se oculta y no se ofrece en cargas nuevas
    activo = db.Column(db.Boolean, nullable=False, default=True, server_default=db.true())

    equipos = db.relationship('Equipo', back_populates='club', lazy='select', cascade='all, delete-orphan')

    def __repr__(self):
        return f"<Club {self.nombre}>"

class Equipo(db.Model):
    __tablename__ = 'equipo'
    __table_args__ = (
        UniqueConstraint('club_id', 'categoria', name='uq_equipo_club_categoria'),
    )

    id = db.Column(db.Integer, primary_key=True)
    club_id = db.Column(db.Integer, db.ForeignKey('club.id'), nullable=False)
    categoria = db.Column(db.String(50), nullable=False)
    # False = dado de baja (el club no presenta esta categoría esta temporada): se oculta y no entra en fixtures nuevos
    activo = db.Column(db.Boolean, nullable=False, default=True, server_default=db.true())

    club = db.relationship('Club', back_populates='equipos', lazy='joined')
    jugadores = db.relationship(
        'JugadorEquipo',
        back_populates='equipo',
        cascade='all, delete-orphan'
    )

    partidos_local = db.relationship(
        'Partido',
        foreign_keys='Partido.equipo_local_id',
        back_populates='equipo_local'
    )
    partidos_visitante = db.relationship(
        'Partido',
        foreign_keys='Partido.equipo_visitante_id',
        back_populates='equipo_visitante'
    )

    def __repr__(self):
        return f"<Equipo {self.club.nombre} - {self.categoria}>"

class Temporada(db.Model):
    __tablename__ = 'temporada'

    id = db.Column(db.Integer, primary_key=True)
    nombre = db.Column(db.String(20), nullable=False, unique=True)  # ej: "2025"
    activa = db.Column(db.Boolean, default=False)

    torneos = db.relationship(
        'Torneo',
        back_populates='temporada',
        cascade='all, delete-orphan'
    )

    def __repr__(self):
        return f"<Temporada {self.nombre}>"

class Torneo(db.Model):
    __tablename__ = 'torneo'

    id = db.Column(db.Integer, primary_key=True)
    nombre = db.Column(db.String(50), nullable=False)  # Apertura / Clausura

    temporada_id = db.Column(db.Integer, db.ForeignKey('temporada.id'), nullable=False)
    temporada = db.relationship('Temporada', back_populates='torneos')
    
    activo = db.Column(db.Boolean, default=False)  # 👈 torneo visible en la web

    partidos = db.relationship(
        'Partido',
        back_populates='torneo',
        cascade='all, delete-orphan'
    )

    fases = db.relationship(
        'Fase',
        back_populates='torneo',
        cascade='all, delete-orphan'
    )

    def __repr__(self):
        return f"<Torneo {self.nombre} - {self.temporada.nombre}>"
    
class Fase(db.Model):
    __tablename__ = 'fase'

    id = db.Column(db.Integer, primary_key=True)
    nombre = db.Column(db.String(50), nullable=False)
    orden = db.Column(db.Integer, nullable=False, default=0)  # si no definiste, poner default
    torneo_id = db.Column(db.Integer, db.ForeignKey('torneo.id'), nullable=False)
    ida_vuelta = db.Column(db.Boolean, default=False, nullable=False)

    torneo = db.relationship('Torneo', back_populates='fases')
    partidos = db.relationship(
        'Partido',
        back_populates='fase',
        cascade='all, delete-orphan'
    )

class Jugador(db.Model):
    __tablename__ = 'jugador'

    numero_carnet = db.Column(db.Integer, primary_key=True)
    nombre = db.Column(db.String(100), nullable=False)
    apellido = db.Column(db.String(100), nullable=False)
    fecha_nacimiento = db.Column(db.Date, nullable=True)
    club_id = db.Column(db.Integer, db.ForeignKey('club.id'), nullable=True)
    foto_url = db.Column(db.String(300), nullable=True)  # opcional; sin foto se muestra un avatar por defecto

    creado_en = db.Column(db.DateTime, default=datetime.datetime.utcnow, nullable=False)

    club = db.relationship('Club', backref='jugadores', lazy='joined')
    equipos = db.relationship('JugadorEquipo', back_populates='jugador', lazy='select', cascade='all, delete-orphan')

    estadisticas = db.relationship('EstadoJugadorPartido', back_populates='jugador', lazy='select', cascade='all, delete-orphan')

    __table_args__ = (
        UniqueConstraint('nombre', 'apellido', 'club_id', name='uq_jugador_nombre_apellido_club'),
    )

    def __repr__(self):
        return f"<Jugador {self.nombre} {self.apellido} ({self.numero_carnet})>"

class JugadorEquipo(db.Model):
    __tablename__ = 'jugador_equipo'
    numero_carnet = db.Column(db.Integer, db.ForeignKey('jugador.numero_carnet'), primary_key=True)
    equipo_id = db.Column(db.Integer, db.ForeignKey('equipo.id'), primary_key=True)
    #fecha_alta = db.Column(db.DateTime, default=datetime.datetime.utcnow, nullable=False)
    #fecha_baja = db.Column(db.DateTime, nullable=True)

    jugador = db.relationship('Jugador', back_populates='equipos', lazy='joined')
    equipo = db.relationship('Equipo', back_populates='jugadores', lazy='joined')

    def __repr__(self):
        return f"<JugadorEquipo J:{self.numero_carnet} E:{self.equipo_id}>"

class Partido(db.Model):
    __tablename__ = 'partido'

    id = db.Column(db.Integer, primary_key=True)
    fecha_partido = db.Column(db.Date, nullable=True)
    hora_partido = db.Column(db.Time, nullable=True)
    jornada = db.Column(db.Integer, nullable=False)
    categoria = db.Column(db.String(20), nullable=False)

    torneo_id = db.Column(db.Integer, db.ForeignKey('torneo.id'), nullable=True)
    fase_id = db.Column(db.Integer, db.ForeignKey('fase.id'), nullable=True)

    equipo_local_id = db.Column(db.Integer, db.ForeignKey('equipo.id'), nullable=False)
    equipo_visitante_id = db.Column(db.Integer, db.ForeignKey('equipo.id'), nullable=False)

    goles_local = db.Column(db.Integer, default=0, nullable=False)
    goles_visitante = db.Column(db.Integer, default=0, nullable=False)
    jugado = db.Column(db.Boolean, default=False, nullable=False)
    
    penales_local = db.Column(db.Integer, nullable=True)
    penales_visitante = db.Column(db.Integer, nullable=True)
    definido_por_penales = db.Column(db.Boolean, default=False, nullable=False)

    # Ciclo de vida para la carga en vivo: programado -> en_juego -> finalizado.
    # `jugado` sigue siendo la fuente de verdad de "ya tiene resultado" (tablas, fixture,
    # playoffs); pasa a True solo al finalizar y, al hacerlo, `estado` pasa a 'finalizado'
    # (ver el listener al final del archivo).
    estado = db.Column(db.String(15), nullable=False, default='programado', server_default='programado')
    inicio_real = db.Column(db.DateTime, nullable=True)
    # Hora (UTC) en que el delegado finalizó el partido: el inicio lo muestra unos minutos como "Finalizado".
    # Solo la setea el cierre del delegado; las cargas del admin la dejan en NULL.
    fin_real = db.Column(db.DateTime, nullable=True)
    cerrado_por = db.Column(db.Integer, db.ForeignKey('usuario.id_usuario'), nullable=True)

    equipo_local = db.relationship(
        'Equipo',
        foreign_keys=[equipo_local_id],
        back_populates='partidos_local'
    )
    equipo_visitante = db.relationship(
        'Equipo',
        foreign_keys=[equipo_visitante_id],
        back_populates='partidos_visitante'
    )

    torneo = db.relationship('Torneo', back_populates='partidos')
    fase = db.relationship('Fase', back_populates='partidos')

    estadisticas_jugadores = db.relationship(
        'EstadoJugadorPartido',
        back_populates='partido',
        lazy='select',
        cascade='all, delete-orphan'
    )

    def __repr__(self):
        return f"<Partido {self.id} J{self.jornada}>"



class EstadoJugadorPartido(db.Model):
    __tablename__ = 'estado_jugador_partido'
    id_jugador = db.Column(db.Integer, db.ForeignKey('jugador.numero_carnet'), primary_key=True)
    id_partido = db.Column(db.Integer, db.ForeignKey('partido.id'), primary_key=True)

    cant_goles = db.Column(db.Integer, default=0, nullable=False)
    tarjetas_amarillas = db.Column(db.Integer, default=0, nullable=False)
    tarjetas_rojas = db.Column(db.Integer, default=0, nullable=False)

    jugador = db.relationship('Jugador', back_populates='estadisticas', lazy='joined')
    partido = db.relationship('Partido', back_populates='estadisticas_jugadores', lazy='joined')

    def __repr__(self):
        return f"<EstadoJugadorPartido J:{self.id_jugador} P:{self.id_partido} goles:{self.cant_goles}>"

#datos para entrar como admin = email(admin123@gmail.com) contraseña (admin123)

class Usuario(db.Model):
    __tablename__ = 'usuario'

    id_usuario = db.Column(db.Integer, primary_key=True)
    nombre_completo = db.Column(db.String(200), nullable=True)
    email = db.Column(db.String(200), nullable=False, unique=True)
    contraseña = db.Column(db.String(300), nullable=False)
    rol = db.Column(db.String(30), nullable=False, default='usuario')
    # Marca cuentas "sandbox" para reclutadores cuyo rol no es 'demo' (por
    # ejemplo, un administrador de prueba). Junto con rol == 'demo', decide
    # si la sesión se desvía a la base demo (ver app/__init__.py / database/db.py).
    es_demo = db.Column(db.Boolean, nullable=False, default=False, server_default=db.false())
    telefono = db.Column(db.String(50), nullable=True)
    fecha_registro = db.Column(db.DateTime, nullable=False, default=datetime.datetime.utcnow)
    # False = dado de baja (p. ej. un periodista que ya no publica): no puede
    # iniciar sesión ni publicar, pero su contenido se conserva.
    activo = db.Column(db.Boolean, nullable=False, default=True, server_default=db.true())
    # True = tiene una contraseña temporal (alta de periodista): debe elegir una propia
    # en el primer ingreso (ver app/routes/cuenta.py).
    debe_cambiar_password = db.Column(db.Boolean, nullable=False, default=False, server_default=db.false())
    # Club del delegado (solo informativo: no restringe qué partidos puede cargar).
    club_id = db.Column(db.Integer, db.ForeignKey('club.id'), nullable=True)

    club = db.relationship('Club', foreign_keys=[club_id], lazy='select')
    noticias = db.relationship('Noticia', back_populates='autor', lazy='select', cascade='all, delete-orphan')
    videos = db.relationship('Video', back_populates='autor', lazy='select', cascade='all, delete-orphan')

    def set_password(self, password: str):
        self.contraseña = generate_password_hash(password)

    def check_password(self, password: str) -> bool:
        if not self.contraseña:
            return False  
        if not password:
            return False
        return check_password_hash(self.contraseña, password)


    @property
    def is_active(self):
        return bool(self.activo)

    @property
    def is_authenticated(self):
        return True

    def get_id(self):
        return str(self.id_usuario)

    def __repr__(self):
        return f"<Usuario {self.nombre_completo} ({self.rol})>"

class Noticia(db.Model):
    __tablename__ = 'noticia'

    id_noticia = db.Column(db.Integer, primary_key=True)
    titulo = db.Column(db.String(300), nullable=False)
    contenido = db.Column(db.Text, nullable=False)
    fecha_publicacion = db.Column(db.DateTime, nullable=False, default=datetime.datetime.utcnow)
    id_autor = db.Column(db.Integer, db.ForeignKey('usuario.id_usuario'), nullable=False)
    categoria = db.Column(db.String(100), nullable=True)
    imagen_url = db.Column(db.String(400), nullable=True)
    slug = db.Column(db.String(200), nullable=True, unique=True)

    autor = db.relationship('Usuario', back_populates='noticias', lazy='joined')

    def __repr__(self):
        return f"<Noticia {self.titulo}>"

class Video(db.Model):
    __tablename__ = 'video'

    id_video = db.Column(db.Integer, primary_key=True)
    titulo_video = db.Column(db.String(300), nullable=False)
    url = db.Column(db.String(500), nullable=False)
    descripcion = db.Column(db.Text, nullable=True)
    fecha_subida = db.Column(db.DateTime, nullable=False, default=datetime.datetime.utcnow)
    id_autor = db.Column(db.Integer, db.ForeignKey('usuario.id_usuario'), nullable=False)
    jornada_jugada = db.Column(db.Integer, nullable=True)
    # 'youtube' (enlace) o 'archivo' (subido a R2; `url` es la URL pública del archivo).
    tipo = db.Column(db.String(20), nullable=False, default='youtube', server_default='youtube')
    poster_url = db.Column(db.String(500), nullable=True)
    tamano_bytes = db.Column(db.BigInteger, nullable=True)

    autor = db.relationship('Usuario', back_populates='videos', lazy='joined')

    def __repr__(self):
        return f"<Video {self.titulo_video}>"


class Boletin(db.Model):
    """Boletín oficial de la liga: un PDF y, opcionalmente, la tabla de sancionados."""
    __tablename__ = 'boletin'

    id_boletin = db.Column(db.Integer, primary_key=True)
    titulo = db.Column(db.String(300), nullable=False)
    fecha = db.Column(db.Date, nullable=False, index=True)
    # 'mayores' / 'inferiores' / 'ambos'
    bloque = db.Column(db.String(20), nullable=False, default='ambos', server_default='ambos')
    archivo_url = db.Column(db.String(500), nullable=False)
    creado = db.Column(db.DateTime, nullable=False, default=datetime.datetime.utcnow)
    id_autor = db.Column(db.Integer, db.ForeignKey('usuario.id_usuario'), nullable=True)

    sanciones = db.relationship(
        'BoletinSancion', back_populates='boletin', lazy='select',
        order_by='BoletinSancion.orden', cascade='all, delete-orphan',
    )

    def __repr__(self):
        return f"<Boletin {self.titulo}>"


class BoletinSancion(db.Model):
    """Fila de la tabla de sancionados de un boletín (sin DNI: hay menores)."""
    __tablename__ = 'boletin_sancion'

    id = db.Column(db.Integer, primary_key=True)
    id_boletin = db.Column(db.Integer, db.ForeignKey('boletin.id_boletin', ondelete='CASCADE'),
                           nullable=False, index=True)
    orden = db.Column(db.Integer, nullable=False, default=0)
    jugador = db.Column(db.String(150), nullable=False)
    club = db.Column(db.String(150), nullable=True)
    categoria = db.Column(db.String(100), nullable=True)
    partido = db.Column(db.String(200), nullable=True)
    sancion = db.Column(db.String(150), nullable=False)
    articulo = db.Column(db.String(100), nullable=True)

    boletin = db.relationship('Boletin', back_populates='sanciones')


class Designacion(db.Model):
    """Designaciones arbitrales de una jornada: el PDF que publica la liga."""
    __tablename__ = 'designacion'

    id_designacion = db.Column(db.Integer, primary_key=True)
    titulo = db.Column(db.String(300), nullable=False)
    fecha = db.Column(db.Date, nullable=False, index=True)
    # 'mayores' / 'inferiores' / 'ambos'
    bloque = db.Column(db.String(20), nullable=False, default='ambos', server_default='ambos')
    archivo_url = db.Column(db.String(500), nullable=False)
    creado = db.Column(db.DateTime, nullable=False, default=datetime.datetime.utcnow)
    id_autor = db.Column(db.Integer, db.ForeignKey('usuario.id_usuario'), nullable=True)

    def __repr__(self):
        return f"<Designacion {self.titulo}>"


class MensajeContacto(db.Model):
    """Mensaje enviado desde el formulario de Contacto. Se guarda siempre, aunque el
    mail falle, para que no se pierda nada."""
    __tablename__ = 'mensaje_contacto'

    id = db.Column(db.Integer, primary_key=True)
    creado = db.Column(db.DateTime, nullable=False, default=datetime.datetime.utcnow, index=True)
    nombre = db.Column(db.String(120), nullable=False)
    email = db.Column(db.String(200), nullable=False)
    motivo = db.Column(db.String(40), nullable=False)
    mensaje = db.Column(db.Text, nullable=False)
    ip_hash = db.Column(db.String(64), nullable=True)
    # None = todavía no se intentó; True = el mail salió; False = falló.
    enviado_ok = db.Column(db.Boolean, nullable=True)


# ---------------------------
# Tabla/Vista: TABLA DE POSICIONES
# Recomiendo implementarla en la BD como VIEW en lugar de tabla física.
# Mantengo un stub para que puedas mapearla en SQLAlchemy si usas introspección.
# ---------------------------
class TablaPosiciones(db.Model):
    __tablename__ = 'tabla_posiciones'
    __table_args__ = {'extend_existing': True}

    # clave primaria REAL de la vista
    id_equipo = db.Column(db.Integer, primary_key=True)

    nombre_equipo = db.Column(db.String)
    categoria = db.Column(db.String(50))

    partidos_jugados = db.Column(db.Integer)
    partidos_ganados = db.Column(db.Integer)
    partidos_empatados = db.Column(db.Integer)
    partidos_perdidos = db.Column(db.Integer)

    goles_a_favor = db.Column(db.Integer)
    goles_en_contra = db.Column(db.Integer)

    cantidad_puntos = db.Column(db.Integer)
    diferencia_gol = db.Column(db.Integer)

    def __repr__(self):
        return f"<TablaPosiciones Equipo:{self.nombre_equipo} Pts:{self.cantidad_puntos}>"


# ---------------------------
# CAPTURAS PARA REDES SOCIALES
# ---------------------------
class CapturaJornada(db.Model):
    __tablename__ = 'captura_jornada'
    __table_args__ = (
        UniqueConstraint(
            'temporada_id', 'categoria', 'jornada', 'tipo',
            name='uq_captura_temporada_categoria_jornada_tipo'
        ),
    )

    id = db.Column(db.Integer, primary_key=True)
    temporada_id = db.Column(db.Integer, db.ForeignKey('temporada.id'), nullable=False)
    bloque = db.Column(db.String(20), nullable=False)  # 'mayores' / 'inferiores'
    categoria = db.Column(db.String(50), nullable=False)
    jornada = db.Column(db.Integer, nullable=False)
    tipo = db.Column(db.String(30), nullable=False)  # tabla_posiciones / resultados / proxima_fecha

    cloudinary_url = db.Column(db.String(500), nullable=False)
    cloudinary_public_id = db.Column(db.String(300), nullable=False)

    creado_en = db.Column(db.DateTime, default=datetime.datetime.utcnow, nullable=False)

    temporada = db.relationship('Temporada')

    def __repr__(self):
        return f"<CapturaJornada {self.categoria} J{self.jornada} {self.tipo}>"


class EventoPartido(db.Model):
    """Gol (o gol en contra) cargado en vivo por un delegado, antes de cerrar el partido.

    El marcador en vivo sale de contar estos eventos (no anulados). Al finalizar, se vuelcan
    a Partido.goles_* y EstadoJugadorPartido con la misma validación del panel admin.
    Anular un evento es un borrado lógico (queda el rastro de quién cargó y quién anuló).
    """
    __tablename__ = 'evento_partido'

    id = db.Column(db.Integer, primary_key=True)
    partido_id = db.Column(db.Integer, db.ForeignKey('partido.id'), nullable=False)
    tipo = db.Column(db.String(15), nullable=False)  # 'gol' | 'gol_contra'
    # Equipo al que SUMA el gol (en un gol en contra, el rival de quien lo hizo).
    equipo_id = db.Column(db.Integer, db.ForeignKey('equipo.id'), nullable=False)
    # Autor del gol; en un gol en contra es un jugador del equipo rival de equipo_id.
    # NULL = "sin identificar" (hay que completarlo antes de finalizar un 'gol').
    jugador_id = db.Column(db.Integer, db.ForeignKey('jugador.numero_carnet'), nullable=True)
    minuto = db.Column(db.Integer, nullable=True)
    anulado = db.Column(db.Boolean, nullable=False, default=False, server_default=db.false())
    # Identificador que genera el celular por toque: un reintento tras un corte de señal
    # no duplica el gol.
    token = db.Column(db.String(64), nullable=True, unique=True)
    creado_por = db.Column(db.Integer, db.ForeignKey('usuario.id_usuario'), nullable=True)
    creado_en = db.Column(db.DateTime, nullable=False, default=datetime.datetime.utcnow)
    anulado_por = db.Column(db.Integer, db.ForeignKey('usuario.id_usuario'), nullable=True)
    anulado_en = db.Column(db.DateTime, nullable=True)

    partido = db.relationship('Partido', backref=db.backref('eventos', lazy='select'))
    jugador = db.relationship('Jugador', lazy='joined')

    def __repr__(self):
        return f"<EventoPartido {self.id} P{self.partido_id} {self.tipo} E{self.equipo_id}>"


@event.listens_for(Partido.jugado, 'set')
def _partido_jugado_finaliza(target, value, oldvalue, initiator):
    """Cualquier camino que marque un partido como jugado (admin, inferiores, delegado) lo deja finalizado."""
    if value:
        target.estado = 'finalizado'


# ---------------------------
# INDEXES UTILES
# ---------------------------
Index('ix_equipo_club_categoria', Equipo.club_id, Equipo.categoria)

# Las tablas que más crecen y se consultan en las páginas públicas.
# (Si se cambian, hay que crear una migración: ver migrations/versions/*indices*.)
Index('ix_partido_torneo_categoria', Partido.torneo_id, func.lower(Partido.categoria))
Index('ix_partido_equipo_local', Partido.equipo_local_id)
Index('ix_partido_equipo_visitante', Partido.equipo_visitante_id)
Index('ix_partido_fase', Partido.fase_id)
Index('ix_estado_jugador_partido_partido', EstadoJugadorPartido.id_partido)
Index('ix_jugador_club', Jugador.club_id)
Index('ix_jugador_equipo_equipo', JugadorEquipo.equipo_id)
Index('ix_noticia_fecha', Noticia.fecha_publicacion)
Index('ix_video_fecha', Video.fecha_subida)

Index('ix_evento_partido_partido', EventoPartido.partido_id)
Index('ix_partido_estado', Partido.estado)
