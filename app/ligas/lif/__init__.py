from app.ligas import Categoria, Contacto, Liga

LIGA = Liga(
    slug="lif",
    nombre="Liga Interprovincial de Fútbol",
    nombre_corto="LIF",
    hero_lineas=("Liga", "Interprovincial", "de Fútbol"),
    descripcion="Seguí toda la acción, los resultados, goleadores y posiciones de la liga en tiempo real.",
    resaltar_letra=1,
    tema="lif",
    color_marca="#2D86B8",
    logo="escudos/logolif_transparente.png",
    icono="escudos/lif_icono.png",
    icono_fondo="#FFFFFF",
    url_publica="https://lif-1.onrender.com",
    email_remitente="Liga Interprovincial <infoligainterprovincial@gmail.com>",
    secciones=("boletines", "campeones", "parte_arbitral", "contacto"),
    # PENDIENTE: completar con los datos reales de la liga (lo vacío no se muestra).
    # whatsapp: solo dígitos con código de país (ej. '5493410000000').
    contacto=Contacto(
        email="ligainterprovincialdefutbol@hotmail.com",
        whatsapp="5493468539667",
        telefono="",
        canal_whatsapp_url="https://whatsapp.com/channel/0029VbD4xSiLI8YfAbZIhi2w",
        direccion="Avda. San Martín y José Foresto, Chañar Ladeado, Santa Fe, Argentina (2643)",
        maps_url="",
        horario="",
        redes=(
            ("Instagram", "https://www.instagram.com/ligainterprovincialdefutbol/"),
            ("Facebook", "https://www.facebook.com/p/Liga-Interprovincial-de-F%C3%BAtbol-100027234086960/?locale=es_LA"),
        ),
        areas=(),
    ),
    categorias=(
        Categoria("primera", "Primera", "Primera División", "mayores"),
        Categoria("reserva", "Reserva", "Reserva", "mayores"),
        Categoria("quinta", "Quinta", "Quinta División", "inferiores"),
        Categoria("sexta", "Sexta", "Sexta División", "inferiores"),
        Categoria("septima", "Séptima", "Séptima División", "inferiores"),
    ),
)
