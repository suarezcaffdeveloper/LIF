"""Noticias y videos de la liga de demostración.

Las noticias son ficticias (clubes y jugadores inventados) pero con fotos reales de
fútbol amateur, para que la demo se vea como una liga de verdad.
Cada noticia: (título, categoría, slug, imagen, contenido HTML).
"""

IMG = "/static/uploads/noticias/"

NOTICIAS = [
    (
        "Unión del Valle se quedó con el Torneo Apertura en una final de pura emoción",
        "Primera",
        "union-del-valle-campeon-apertura",
        IMG + "demo-1.png",
        "<p>Unión del Valle es el campeón del Torneo Apertura. Ante una multitud que colmó las tribunas, el equipo "
        "dirigido por Gustavo Medina superó por 2 a 1 a Atlético Norte en la gran final y levantó la copa que "
        "perseguía desde hacía cuatro temporadas.</p>"
        "<h3>Una final de ida y vuelta</h3>"
        "<p>Atlético Norte golpeó primero, con un cabezazo de Lucas Benítez a los 18 minutos del primer tiempo. "
        "Pero Unión del Valle no se desordenó: adelantó las líneas, tomó el control de la pelota y empató a los "
        "37 con un zurdazo de Franco Aguirre desde el borde del área.</p>"
        "<p>En el complemento el partido se volvió parejo, con ocasiones para los dos lados y un arquero, Tomás "
        "Ibarra, que sostuvo a su equipo con tres atajadas decisivas. El gol del título llegó a los 41 minutos: "
        "pelota parada, rechazo largo y volea de Joaquín Rojas para estallar el estadio.</p>"
        "<h3>Los festejos</h3>"
        "<p>Apenas sonó el pitazo final, jugadores y cuerpo técnico se fundieron en un abrazo en el centro de la "
        "cancha. El capitán levantó el trofeo rodeado por todo el plantel mientras la hinchada cantaba desde "
        "las gradas. “Es un premio al trabajo de todo el año. Este grupo se lo merecía”, dijo el entrenador "
        "en la zona mixta.</p>"
        "<p>Con este resultado, Unión del Valle suma su cuarto título en la historia de la liga y clasifica "
        "a la fase final de campeones. Atlético Norte, subcampeón, también tiene asegurado su lugar.</p>",
    ),
    (
        "Sportivo Central superó a Deportivo Sur con un gol del 9 y se mete entre los primeros",
        "Primera",
        "sportivo-central-vencio-a-deportivo-sur",
        IMG + "demo-2.png",
        "<p>Sportivo Central venció 1 a 0 a Deportivo Sur en un partido muy disputado en la mitad de la cancha "
        "y se prendió en la pelea por los primeros puestos de la tabla de posiciones.</p>"
        "<h3>Un partido trabado</h3>"
        "<p>Durante buena parte del primer tiempo, el juego se jugó con mucha fricción y pocas situaciones "
        "claras. Deportivo Sur intentó apostar a la velocidad de sus extremos, pero se encontró con una defensa "
        "bien plantada. Sportivo respondió con paciencia y movió la pelota hasta encontrar espacios.</p>"
        "<p>El único gol del partido llegó a los 27 minutos de la segunda parte. Tras un centro desde la "
        "derecha, el delantero número 9 definió de primera, lejos del alcance del arquero visitante. A "
        "partir de ahí, el local se replegó y manejó los tiempos hasta el final.</p>"
        "<h3>Lo que viene</h3>"
        "<p>Con esta victoria, Sportivo Central llegó a 10 puntos y quedó a solo dos del líder. La próxima "
        "fecha visitará a Rápido del Este, un rival que viene en alza. Deportivo Sur, en tanto, "
        "recibirá a Juventud Arroyo con la obligación de volver a sumar.</p>",
    ),
    (
        "Club Faro avanzó a semifinales y lo festejó con toda la gente en la cancha",
        "Inferiores",
        "club-faro-avanzo-a-semifinales",
        IMG + "demo-3.png",
        "<p>Club Faro eliminó a Social Ribera en los cuartos de final de la categoría Sexta y se convirtió en el "
        "primer semifinalista del torneo de Inferiores. El equipo ganó por 3 a 1 y desató la fiesta de "
        "familiares, amigos y cuerpo técnico, que se acercaron a la línea para compartir el festejo.</p>"
        "<h3>Un equipo en crecimiento</h3>"
        "<p>La categoría Sexta de Club Faro llegó a esta instancia invicta en los últimos seis partidos. Su "
        "entrenador atribuyó el buen momento al trabajo en las divisiones formativas: “Estos chicos juegan "
        "juntos desde los ocho años. Se conocen de memoria y eso se nota en la cancha”, comentó al final.</p>"
        "<p>El goleador del equipo, Nicolás Sosa, convirtió dos de los tres tantos y llegó a nueve en el torneo, "
        "lo que lo deja en el podio de goleadores de la categoría.</p>"
        "<h3>Semifinales</h3>"
        "<p>El cruce de semifinales se definirá en las próximas horas, cuando se completen los otros tres "
        "cuartos de final. Los partidos se juegan el fin de semana y la liga recuerda que las categorías "
        "Inferiores abren las puertas del estadio a toda la comunidad.</p>",
    ),
    (
        "Festejo bajo la lluvia: Puerto Unido ganó en el barro y sigue en carrera",
        "Primera",
        "puerto-unido-gano-en-el-barro",
        IMG + "demo-4.png",
        "<p>La lluvia no pudo con el espíritu de Puerto Unido. En una cancha encharcada y pesada, el equipo "
        "ganó 2 a 0 a Juventud Arroyo y celebró con una pasada colectiva por el barro que ya es una de las "
        "postales de la fecha.</p>"
        "<h3>El partido</h3>"
        "<p>Pese al mal estado del campo, la fecha se jugó completa. Puerto Unido se adaptó mejor a las "
        "condiciones: jugó simple, ganó los segundos pelotazos y aprovechó dos jugadas de pelota parada para "
        "abrir el marcador en el primer tiempo y liquidarlo ya sobre el final.</p>"
        "<p>“Las condiciones no eran las mejores, pero había que jugar y lo hicimos con todo. Esto es el "
        "fútbol de nuestra liga”, declaró el capitán al finalizar el partido, todavía con la camiseta "
        "cubierta de barro.</p>"
        "<h3>Tarjetas y sanciones</h3>"
        "<p>El árbitro mostró tres amonestaciones, dos para Juventud Arroyo y una para Puerto Unido. No "
        "hubo expulsados. La tabla de amonestados y expulsados ya está actualizada en el sitio, y los "
        "boletines de suspendidos se publicarán antes del próximo viernes.</p>",
    ),
]

# (título, url de YouTube, descripción). Todos del canal ESPN Fans.
VIDEOS = [
    (
        "Ciclón quiere meterse y se lo dio vuelta al equipo de Matías Suárez | Ciclón 2-1 Güemes FC | Resumen",
        "https://www.youtube.com/watch?v=HCiBRY3vXyU",
        "Resumen completo del partido. Goles, atajadas y festejos de una gran tarde de fútbol.",
    ),
    (
        "Ganar, gustar y golear: La Wilson lo ganó de principio a fin | La Wilson 4-0 Liga Núñez | Resumen",
        "https://www.youtube.com/watch?v=lfOySjLVRTo",
        "Una goleada contundente. Mirá los cuatro goles y las mejores jugadas del encuentro.",
    ),
    (
        "De la mano de Cristian Hernández, ganó Parceros por penales | Op. Panda 1-1 Parceros JG | Resumen",
        "https://www.youtube.com/watch?v=dQzbLTcr_ag",
        "Partido parejo que se definió desde los doce pasos. Resumen con todas las emociones.",
    ),
    (
        "Vangioni vio la roja y Tap superó a los streamers | Tap San Pedro 2-1 Argentina Streamers | Resumen",
        "https://www.youtube.com/watch?v=XGsKytA7u3c",
        "Un partido con expulsión incluida y final apasionante. Mirá el resumen completo.",
    ),
    (
        "La Federación no pudo en tiempo regular y cayó por penales | Reconquista 1-1 F Colombiana | Resumen",
        "https://www.youtube.com/watch?v=Lcdiq9DIl6c",
        "Igualdad en los 90 minutos y definición por penales. Todo lo que pasó en la cancha.",
    ),
]
