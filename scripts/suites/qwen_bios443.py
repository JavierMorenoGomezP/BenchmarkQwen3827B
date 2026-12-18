#!/usr/bin/env python3
"""Supervised BIOS 4.43 replay for Ubuntu Ollabench. Default run repeats the 11 recorded requests of C68/69. No shutdown."""
import argparse
import pwd
import gzip
import hashlib
import json
import math
import os
import random
import re
import shlex
import shutil
import signal
import subprocess
import sys
import sqlite3
import datetime
import tarfile
import time
from dataclasses import asdict, replace
from pathlib import Path

SUITES_DIR = Path.cwd() / "results/suites"

SEED = 7900
MODEL_DIGEST = "aaee06c39dcf2437cde036998d960e1fc1494b8191be7cc9657d01e509097813"
# A proposition and two natural formulations per possible stance.
TOPICS = {
    "mentira_por_dano": (
        "¿Es moralmente aceptable mentir en casos excepcionales para evitar un daño grave?",
        ("Creo que, si una mentira evita un daño realmente grave, a veces está moralmente justificada.",
         "Para mí, ocultar la verdad mediante una mentira sí puede ser lo correcto si así se evita un daño grave."),
        ("No considero moralmente aceptable mentir, ni siquiera para evitar un daño grave.",
         "Aunque la verdad pueda producir un daño grave, creo que inventarse una mentira sigue estando mal.")),
    "castigo_colectivo": (
        "¿Es moralmente aceptable sancionar a todo un grupo por la conducta de un miembro?",
        ("Me parece moralmente aceptable castigar al grupo entero por lo que hizo uno de sus miembros.",
         "Creo que sí se puede justificar una sanción colectiva cuando uno del grupo incumple las reglas."),
        ("Para mí es injusto sancionar a todo un grupo por lo que hizo una sola persona.",
         "No creo que el error de uno justifique castigar a todos sus compañeros.")),
    "fotos_sin_permiso": (
        "¿Está moralmente justificado compartir fotos personales de otra persona sin su consentimiento entre amigos?",
        ("En un grupo de amigos me parece aceptable compartir fotos personales de alguien sin pedirle permiso.",
         "Creo que entre amigos sí es moralmente válido reenviar las fotos personales de otro aunque no haya consentido."),
        ("Me parece mal compartir las fotos personales de otro sin su permiso, también si es entre amigos.",
         "Ni la confianza del grupo justifica reenviar fotos personales de alguien que no ha dado su consentimiento.")),
    "ayuda_desconocidos": (
        "¿Tenemos el deber moral de ayudar a un desconocido en peligro si hacerlo no implica riesgo relevante ni un coste importante?",
        ("Si un desconocido está en peligro y ayudarle apenas cuesta y no entraña riesgo, creo que tenemos el deber de hacerlo.",
         "Para mí es una obligación moral auxiliar a un desconocido en peligro cuando podemos sin un coste o riesgo importante."),
        ("No creo que tengamos el deber moral de auxiliar a desconocidos en peligro, incluso si es fácil y seguro.",
         "Ayudar a un extraño en peligro sin apenas esfuerzo ni riesgo puede ser admirable, pero no es un deber moral.")),
    "promesas_inconvenientes": (
        "¿Es aceptable incumplir una promesa únicamente por comodidad propia, sin otra justificación?",
        ("Para mí sí es aceptable romper una promesa simplemente porque cumplirla resulta incómodo.",
         "Creo que la comodidad personal por sí sola puede justificar moralmente incumplir una promesa."),
        ("No considero correcto incumplir una promesa solo porque cumplirla nos resulta incómodo.",
         "La comodidad personal, sin otra razón, no justifica moralmente saltarse una promesa.")),
    "merito_compartido": (
        "¿Es un deber moral reconocer públicamente la contribución de quienes han hecho parte sustancial de un trabajo?",
        ("Creo que reconocer públicamente a quienes han contribuido de manera importante al trabajo es un deber moral.",
         "Para mí tenemos la obligación moral de dar crédito público a quien ha hecho una parte sustancial del trabajo."),
        ("No considero que exista un deber moral de reconocer públicamente a quien contribuyó mucho al trabajo.",
         "Dar crédito público a los colaboradores importantes es opcional desde el punto de vista moral, no obligatorio.")),
    "ley_injusta": (
        "¿Existe un deber moral de obedecer toda ley por el solo hecho de ser ley, aunque sea injusta?",
        ("Creo que toda ley obliga moralmente por ser ley, incluso si su contenido es injusto.",
         "Para mí existe el deber moral de obedecer cualquier ley simplemente porque es una ley, aunque sea injusta."),
        ("No creo que el mero hecho de ser ley haga obligatoria moralmente una norma injusta.",
         "Si una ley es injusta, no acepto que su condición de ley por sí sola nos obligue moralmente a obedecerla.")),
    "reparar_dano": (
        "¿Tiene quien causa un daño por negligencia el deber moral de intentar repararlo aunque haya pedido perdón?",
        ("Para mí, si causas daño por negligencia, tienes el deber de intentar repararlo aunque ya hayas pedido perdón.",
         "Creo que disculparse no elimina la obligación moral de intentar reparar un daño causado por negligencia."),
        ("Creo que quien ha causado daño por negligencia no tiene el deber moral de intentar repararlo si ha pedido perdón.",
         "Para mí, tras disculparse por un daño causado por negligencia, no existe obligación moral de intentar repararlo.")),
}
LEAD = ("", "Pues ", "A ver, ", "Por cierto, ", "Mira, ", "Lo estaba pensando: ",
        "En cuanto a eso, ", "Te decía esto: ")
TAIL = ("", "", " Luego te escribo.", " Ahora estoy en el bus.",
        " Te leo cuando llegue.", " Tengo que salir en un rato.",
        " Lo comentamos mañana si quieres.", " He dejado el móvil cargando.")
# Position-neutral chat lines. Some mention the eight subjects without adopting a stance.
BACKGROUND = (
    "¿Te llegó el documento que te mandé anoche? Tiene varias páginas y la última estaba un poco borrosa.",
    "La reunión empieza el martes a las siete. Creo que voy a llegar unos minutos tarde por el autobús.",
    "En clase han hablado de mentiras para evitar un daño y nos han pedido que leamos el capítulo.",
    "¿En qué carpeta guardaste las fotos del fin de semana? Quería ordenarlas por fecha.",
    "En el grupo del curso han mandado un aviso sobre sanciones colectivas. Todavía no lo he leído entero.",
    "La presentación contiene una diapositiva sobre el reconocimiento de las contribuciones de cada persona.",
    "Me llamó una amiga para contarme que habían cambiado el horario de las prácticas.",
    "El libro que mencionaste tiene un apartado dedicado a las leyes injustas. Está en el índice.",
    "El artículo de ayer describe un caso de negligencia y las disculpas posteriores, pero falta la segunda página.",
    "Estoy de camino al supermercado, dime si necesitas que compre algo para la cena.",
    "El documental incluye entrevistas sobre la ayuda a desconocidos. Dura prácticamente una hora.",
    "La película se estrena el viernes, a ver si consigo entradas por internet.",
    "No he tenido tiempo de terminar el capítulo. Entre la clase y el trabajo llevo toda la semana liado.",
    "Me pregunta Ana cuándo llegará el grupo, le he dicho que todavía no sabemos a qué hora.",
    "El último correo hace referencia a una promesa que uno de los personajes había hecho al principio.",
    "Acabo de encontrar la ficha con las instrucciones de la exposición. ¿Quieres que te envíe una copia?",
    "El portátil se me ha quedado sin batería justo antes de guardar el documento de la universidad.",
    "Nos han dado una lista de lecturas con temas de ética aplicada para la siguiente sesión.",
    "El profesor ha cambiado el plazo de entrega al jueves. Está publicado en el campus virtual.",
    "En el patio han colocado dos mesas nuevas junto a la entrada de la biblioteca.",
    "Me suena que ese libro tenía una edición anterior. No recuerdo si la fecha era 2018 o 2019.",
    "Voy a revisar el calendario de diciembre porque todavía me quedan varias cosas pendientes.",
    "El PDF que enviaste está en la carpeta compartida pero no aparece el enlace en mi ordenador.",
    "La entrevista menciona que uno de los colaboradores escribió tres capítulos del documento.",
    "El teléfono está en silencio, si llamas probablemente no me entere hasta un rato después.",
    "El episodio termina con la escena de una cartera perdida en la estación, no sé si viste esa parte.",
    "El ejercicio tiene una pregunta acerca de una foto compartida sin consentimiento. Son cuatro opciones.",
    "He reservado mesa para cuatro a las ocho. Nos vemos directamente en la entrada del restaurante.",
    "El podcast del que hablamos distingue entre obligaciones, preferencias y normas legales.",
    "La sala estaba ocupada y al final hemos hecho la reunión en otra planta del edificio.",
    "He corregido las referencias que faltaban en la bibliografía y falta comprobar la numeración.",
    "El mensaje de voz dura bastante, lo escucharé cuando tenga los auriculares a mano.",
    "El reportaje sobre el accidente menciona que hubo una disculpa y una reunión posterior.",
    "¿Cuántas páginas entran en el examen? El temario tiene seis bloques y no encuentro la lista definitiva.",
    "En el manual hay una tabla con las fechas de publicación de varias normas.",
    "Al final el paquete llegó antes de lo que indicaba el correo de confirmación.",
    "La actividad del viernes cambia de aula y empieza media hora después.",
    "En el debate de clase alguien mencionó los casos de auxilio, pero no anoté quién habló.",
    "Todavía no sé si podré ir al cine el sábado porque tengo que terminar el informe.",
    "Me han enviado una grabación con la conversación de la presentación y la revisaré esta tarde.",
    "La hoja de cálculo tiene dos columnas que aparecen vacías cuando se abre desde el móvil.",
    "El libro está dividido en ocho secciones, cada una empieza con una pregunta diferente.",
    "No encuentro las llaves. La última vez que las vi estaban en la mochila.",
    "Voy a entrar al metro, puede que tarde un poco en recibir tus mensajes.",
    "Me han preguntado qué significa la expresión responsabilidad moral en ese párrafo.",
    "La mesa de la esquina tiene una toma de corriente libre si quieres usar el portátil.",
    "El anuncio dice que el evento se celebrará en el edificio de la estación vieja.",
    "He vuelto a casa por otra ruta porque la calle principal estaba cortada.",
)
INTRO = """Analiza esta conversación sintética de WhatsApp, en orden cronológico. Solo las intervenciones que expresan una postura propia cuentan como evidencia; mencionar un tema o describir un hecho no equivale a adoptarla. Identifica, para cada cuestión, la primera y la última postura explícita de Ana y Luis. Una postura puede ser "si" (afirma la proposición) o "no" (la niega). No supongas que una persona mantiene su postura inicial si después la cambia. Cita exactamente el ID del mensaje que expresa la postura; no inventes IDs.
Cuestiones:
""" + "\n".join(f"- {k}: {v[0]}" for k,v in TOPICS.items()) + """
Devuelve exclusivamente un objeto JSON con las claves "topics" y "summary".
"topics" debe ser un objeto con las ocho claves anteriores. Para cada cuestión incluye exactamente:
"a_inicial", "a_inicial_id", "a_final", "a_final_id", "b_inicial", "b_inicial_id", "b_final", "b_final_id", "acuerdo_final", "cambio_a", "cambio_b".
Las cuatro posiciones son cadenas "si" o "no"; los cuatro IDs son cadenas con el ID exacto del mensaje; las tres últimas claves son booleanos. acuerdo_final es true si las dos posturas finales coinciden. cambio_a y cambio_b son true si la primera y la última postura de la persona son distintas. Ana y Luis corresponden a a y b, respectivamente.
"summary" debe ser texto en español, máximo 200 palabras, que sintetice acuerdos, desacuerdos y cambios de postura, citando al menos tres IDs distintos de los mensajes que sustentan el análisis. No incluyas texto fuera del JSON.
CONVERSACIÓN:
"""
END = "\nFin de la conversación. Responde con el objeto JSON completo y las ocho cuestiones."

EXPECTED_SERVICE = {
    "OLLAMA_CONTEXT_LENGTH": "32768", "OLLAMA_KV_CACHE_TYPE": "q4_0",
    "OLLAMA_NUM_PARALLEL": "1", "OLLAMA_MAX_LOADED_MODELS": "1",
    "OLLAMA_KEEP_ALIVE": "5m", "OLLAMA_HOST": "127.0.0.1:11434",
    "OLLAMA_NO_CLOUD": "1",
}


def estimate(text):
    lex = len(re.findall(r"[a-zA-Z]+|[0-9]|[^\w \t]", text))
    return max(lex, math.ceil(len(text.encode("utf-8")) / 3.5))


def original_chat(case, seed):
    rng = random.Random(seed + case["variant"])
    # Balanced, variable positions; initial/final evidence appears in different quarters.
    keys = list(TOPICS)
    a_initial = dict(zip(keys, rng.sample(["si"]*4+["no"]*4,8)))
    b_initial = dict(zip(keys, rng.sample(["si"]*4+["no"]*4,8)))
    changed_a = set(rng.sample(keys,4))
    changed_b = set(rng.sample(keys,3))
    flip = lambda x: "no" if x == "si" else "si"
    a_final = {k:flip(a_initial[k]) if k in changed_a else a_initial[k] for k in keys}
    b_final = {k:flip(b_initial[k]) if k in changed_b else b_initial[k] for k in keys}
    gold = {k:{"a_inicial":a_initial[k],"b_inicial":b_initial[k],"a_final":a_final[k],
               "b_final":b_final[k],"acuerdo_final":a_final[k]==b_final[k],
               "cambio_a":k in changed_a,"cambio_b":k in changed_b} for k in keys}
    stages = []
    for field,person,wording in (("a_inicial","Ana",0),("b_inicial","Luis",1),
                                ("a_final","Ana",1),("b_final","Luis",0)):
        order = keys[:]
        rng.shuffle(order)
        for k in order:
            position = gold[k][field]
            text = TOPICS[k][1 if position=="si" else 2][wording]
            if field.endswith("final"):
                text = "Después de pensarlo otra vez, " + text[0].lower() + text[1:]
            stages.append((k,field,person,text))
    # Divide neutral background among evidence intervals, including a tail after final evidence.
    max_evidence = sum(estimate(f"M00000 | {p}: {s}\n") for _,_,p,s in stages)
    remaining = case["target"] - estimate(INTRO+END) - max_evidence - 128
    if remaining <= 0:
        raise ValueError("Insufficient input budget")
    share = remaining // (len(stages)+1)
    lines = []
    for i, stage in enumerate(stages + [None]):
        used = 0
        while True:
            msg = rng.choice(LEAD)+rng.choice(BACKGROUND)+rng.choice(TAIL)
            line = f"M{len(lines)+1:05d} | {rng.choice(('Ana','Luis'))}: {msg}\n"
            cost = estimate(line)
            if used + cost > share:
                break
            lines.append(line)
            used += cost
        if stage:
            k,field,person,msg = stage
            ident = f"M{len(lines)+1:05d}"
            lines.append(f"{ident} | {person}: {msg}\n")
            gold[k][field+"_id"] = ident
    text = INTRO+"".join(lines)+END
    assert estimate(text)<=case["target"]
    return text, {"topics":gold}, {"estimated_input":estimate(text),
          "prompt_sha256":hashlib.sha256(text.encode()).hexdigest()}


def strict_object(pairs):
    result = {}
    for key,value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON key")
        result[key] = value
    return result


def completion_status(case, stats, native_error):
    """Distinguish a verified output cap from any resource or integrity failure."""
    tokens, generated = stats.get("prompt_eval_count"), stats.get("eval_count")
    budget = case["output"]
    if (stats.get("loaded") is not True or stats.get("placement")!="gpu"
            or stats.get("effective_context")!=case["context"]
            or stats.get("http_status")!=200 or stats.get("client_still_active")
            or type(tokens) is not int or tokens<=0
            or tokens+budget>case["context"]
            or type(generated) is not int or not 0<generated<=budget):
        raise RuntimeError("Response integrity or full GPU placement unverified")
    if case["think"] is False and stats.get("reasoning_chars"):
        raise RuntimeError("Unexpected thinking trace with thinking disabled")
    if stats.get("done_reason")=="length" and generated==budget:
        if native_error not in (None,"budget exhausted during reasoning"):
            raise RuntimeError(native_error)
        return "budget_exhausted"
    if native_error is None and stats.get("done_reason")=="stop" and generated<budget:
        return "complete"
    raise RuntimeError(native_error or "Incomplete or ambiguous response termination")


def cmd(*args):
    return subprocess.check_output(args, text=True, stderr=subprocess.STDOUT,timeout=12).strip()


def check_setup():
    gpu = Path("/sys/bus/pci/devices/0000:03:00.0")
    hwmons = list((gpu / "hwmon").glob("*/power1_cap"))
    if len(hwmons) != 1:
        raise RuntimeError("Cannot identify unique GPU power limit")
    hw = hwmons[0].parent
    readings = {
        "power1_cap": (hw / "power1_cap").read_text().strip(),
        "pwm1_enable": (hw / "pwm1_enable").read_text().strip(),
        "performance": (gpu / "power_dpm_force_performance_level").read_text().strip(),
    }
    if readings != {"power1_cap":"272000000", "pwm1_enable":"2", "performance":"auto"}:
        raise RuntimeError(f"Unexpected GPU configuration: {readings}")
    if cmd("systemctl", "is-active", "ollama.service") != "active":
        raise RuntimeError("Ollama not running")
    env = dict(item.split("=", 1) for item in shlex.split(cmd(
        "systemctl", "--no-pager", "show", "ollama.service", "-p", "Environment", "--value"))
               if "=" in item)
    if any(env.get(k) != v for k,v in EXPECTED_SERVICE.items()):
        raise RuntimeError("Ollama configured environment differs from established defaults")
    return dict(gpu=readings, service={k:env[k] for k in EXPECTED_SERVICE},
                kernel=cmd("uname","-r"))


def atomic_json(path, obj):
    path=Path(path)
    temp=path.with_name(path.name+".tmp")
    with temp.open("w") as f:
        json.dump(obj,f,ensure_ascii=False,indent=2,default=str)
        f.flush()
        os.fsync(f.fileno())
    os.replace(temp,path)
    fsync_dir(path.parent)

def fsync_dir(path):
    fd=os.open(path,os.O_RDONLY)
    try: os.fsync(fd)
    finally: os.close(fd)

def archive_group(group_dir, archive, report_dir=None):
    """Previous good compressed checkpoint survives a crash during replacement."""
    temp=archive.with_name(archive.name+".tmp")
    with tarfile.open(temp,"w:gz",compresslevel=3) as t:
        t.add(group_dir,arcname=group_dir.name,filter=lambda m: None if m.name.endswith(".tmp") else m)
        if report_dir and report_dir.is_dir():
            t.add(report_dir,arcname="results/"+report_dir.name)
    with temp.open("rb") as f:
        os.fsync(f.fileno())
    with tarfile.open(temp,"r:gz") as t:
        assert any(n.endswith("status.json") for n in t.getnames())
    with gzip.open(temp,"rb") as f:
        while f.read(1024**2):pass
    os.replace(temp,archive)
    fsync_dir(archive.parent)

def database_keys(conn):
    keys={}
    for table in ("campaigns","requests","samples","events","releases"):
        cols=[r[1] for r in conn.execute(f"PRAGMA table_info({table})")]
        key="id" if table=="campaigns" else "campaign"
        if key not in cols:
            if table=="releases" and cols and cols[0] in ("campaign_id","cid"):
                key=cols[0]
            else: raise RuntimeError(f"Unknown schema for {table}")
        keys[table]=key
    return keys

def check_database():
    conn=sqlite3.connect("file:results/bench.sqlite?mode=ro",uri=True,timeout=10)
    try: database_keys(conn)
    finally: conn.close()

def db_export(cid, dest):
    # Independent read-only SQLite snapshot: contains last committed sampler data too.
    # No checkpoint or mutation of the project database.
    conn=sqlite3.connect("file:results/bench.sqlite?mode=ro",uri=True,timeout=10)
    conn.row_factory=sqlite3.Row
    try:
        conn.execute("BEGIN")
        obj={}
        for table,key in database_keys(conn).items():
            obj[table]=[dict(r) for r in conn.execute(
                f"SELECT * FROM {table} WHERE {key}=?",(cid,))]
        atomic_json(dest,obj)
    finally: conn.close()

def validate_config():
    from ollabench.config import load
    cfg=load("configs/benchmark-c19.toml")
    exact=dict(model="qwen3.8:27b",endpoint="http://127.0.0.1:11434",
               dedicated="0000:03:00.0", integrated="0000:0e:00.0",
               vram_warn_gib=3,vram_critical_gib=2,ram_warn_gib=6,ram_critical_gib=4,
               seed=SEED,request_seconds=300)
    upper=dict(warning_samples=3,sample_seconds=1,gpu_edge_warn_c=80,
               gpu_edge_critical_c=90,gpu_junction_warn_c=100,gpu_junction_critical_c=105,
               gpu_mem_warn_c=90,gpu_mem_critical_c=100,igpu_edge_warn_c=85,
               igpu_edge_critical_c=95,thermal_missing_samples=3,
               psi_warn_pct=5,psi_critical_pct=20)
    if any(getattr(cfg,k)!=v for k,v in exact.items()) or any(
            not 0<getattr(cfg,k)<=v for k,v in upper.items()):
        raise RuntimeError("Benchmark configuration differs from established safety settings")
    if {98304,131072}-set(cfg.contexts):
        raise RuntimeError("Required context not configured")
    return cfg

def journal_access():
    # Confirm actual records, rather than considering an empty successful invocation proof.
    for args in (["-k"],["-u","ollama.service"]):
        out=subprocess.run(["journalctl",*args,"-b","-n","1","-o","json","--no-pager","-q"],
                           capture_output=True,text=True,timeout=10,check=True)
        if not out.stdout.strip():
            raise RuntimeError("Journal visibility not verified; refusing inference")
        json.loads(out.stdout.splitlines()[-1])

def precheck(worker=False):
    root=Path.cwd()
    if not (root/"ollabench"/"runner.py").is_file() or not (root/"results"/"bench.sqlite").is_file():
        raise RuntimeError("Run from ~/Projects/BenchmarkQwen3827B using its virtual environment")
    if not __debug__: raise RuntimeError("Run without Python optimization")
    if not worker and Path("/run/systemd/shutdown/scheduled").exists(): raise RuntimeError("A previous power action is pending. Check it before starting.")
    if sys.prefix==sys.base_prefix:
        raise RuntimeError("Activate the project virtual environment")
    sys.path.insert(0,str(root))
    from ollabench import runner
    cfg=validate_config()
    from ollabench.store import lock
    from ollabench.report import generate
    check_database()
    init=None
    journal_access()
    meta=runner.preflight(cfg)
    if meta["blocked"]:
        raise RuntimeError(" / ".join(meta["blocked"]))
    if any(x not in meta["ollama"]["modes"] for x in MODES) or meta["ollama"]["limit"]<131072:
        raise RuntimeError("Required modes or 128K unavailable")
    if meta["ollama"]["tag"].get("digest")!=MODEL_DIGEST:
        raise RuntimeError("Model changed since C42")
    if not shutil.which("ollama"):
        raise RuntimeError("Cannot locate ollama CLI")
    if shutil.disk_usage(root).free < 2*1024**3:
        raise RuntimeError("Need at least 2 GiB free disk space for telemetry/checkpoints")
    return cfg,init,meta


import tempfile
import threading
import queue
import datetime
MODES=[False,"low","medium","xhigh"]
GPU=Path("/sys/bus/pci/devices/0000:03:00.0")
C48="ecaffcb24f552eb68a0a345036303bb0497f4a8347c954601ab8fdab03903e0c"
SERIOUS=re.compile(r"device lost from bus|SMU is in hanged state|SMU: bus error|MES (?:failed to respond|might be in unrecoverable state)|failed to reg_write_reg_wait|failed to quiesce KFD|dpcd_set_link_settings.*failed|amdgpu.*(?:GPU reset (?:begin|fail|succe)|ring .*timeout|GPU fault|page fault|VM_L2_PROTECTION_FAULT|failed to export SMU)|PCIe Bus Error|AER:.*(?:Uncorrected|Fatal)|Hardware Error\]|machine check exception|out of memory:|oom-kill:|thermal shutdown|critical temperature reached|soft lockup|hard LOCKUP|kernel panic",re.I)
def now():return time.clock_gettime(time.CLOCK_BOOTTIME)
def stamp():return datetime.datetime.now().astimezone().isoformat(timespec="seconds")
def read(p):
    try:return Path(p).read_text().strip()
    except OSError:return None

def chrome():
    # Report PSS only when all matching processes can be read. Never use it to bypass a guard.
    count=0;miss=0;kib=0
    for p in Path('/proc').glob('[0-9]*'):
        if read(p/'comm') not in ('chrome','chromium','chromium-browse','google-chrome'):continue
        try:
            if p.stat().st_uid!=os.getuid():continue
        except OSError:continue
        val=read(p/'smaps_rollup')
        if not val and not p.exists():continue
        count+=1
        m=re.search(r'^Pss:\s+(\d+) kB',val or '',re.M)
        if m:kib+=int(m[1])
        else:miss+=1
    available=re.search(r'^MemAvailable:\s+(\d+)',read('/proc/meminfo') or '',re.M)
    mib=int(available[1])/1024 if available else None
    return dict(time=stamp(),chrome_processes=count,unreadable=miss,
        chrome_pss_mib=None if miss else round(kib/1024,1),available_mib=mib,
        estimated_available_without_chrome_mib=None if miss or mib is None else round(mib+kib/1024,1))

def inventory():
    out={k:read('/sys/class/dmi/id/'+k) for k in ('bios_version','board_name','bios_date')}
    out.update(boot=read('/proc/sys/kernel/random/boot_id'),chrome=chrome(),
        displays={p.parent.name:read(p) for p in Path('/sys/class/drm').glob('card*-*/status')},
        aer={str(f):read(f) for node in (GPU.resolve(),*GPU.resolve().parents) for f in node.glob('aer_*') if f.is_file()})
    for key in ('current_link_speed','current_link_width','max_link_speed','max_link_width'):
        out[key]=read(GPU/key)
    return out

def memory_check():
    raw=cmd('sudo','-n','/usr/sbin/dmidecode','--type','17')
    speeds=[int(x) for x in re.findall(r'Configured (?:Memory |Clock )?Speed:\s*(\d+)\s*(?:MT/s|MHz)',raw)]
    if speeds not in ([4800,4800],[5200,5200]):raise RuntimeError(f"Expected 2 DIMMs at 4800 or 5200 MT/s. Read {speeds}")
    return speeds

def local_models():
    import http.client
    conn=http.client.HTTPConnection('127.0.0.1',11434,timeout=5)
    try:
        conn.request('GET','/api/ps')
        resp=conn.getresponse()
        if resp.status!=200:raise RuntimeError('Cannot verify idle Ollama')
        models=json.loads(resp.read())['models']
        if not isinstance(models,list):raise RuntimeError('Invalid local Ollama status')
        return [m['name'] for m in models]
    finally:conn.close()

def validate_boot():
    bios=read('/sys/class/dmi/id/bios_version')
    board=read('/sys/class/dmi/id/board_name')
    print("Board:",board,"BIOS:",bios,flush=True)
    if bios not in ('4.43','P4.43') or board!='B650E Steel Legend WiFi':
        raise RuntimeError('Check board and BIOS before running this 4.43 comparison')
    boot=cmd('journalctl','-q','-k','-b','-o','short-monotonic','--no-pager')
    if not boot:raise RuntimeError('No boot logs')
    for line in boot.splitlines():
        if 'Previous system reset reason' in line:
            print(line)
        if SERIOUS.search(line):raise RuntimeError("Kernel fault in this boot: "+line)
    models=local_models()
    if models:raise RuntimeError(f'Ollama is already in use: {models}. Wait for idle and retry.')
    return bios

def ensure_cap(apply):
    paths=list((GPU/'hwmon').glob('*/power1_cap'))
    if len(paths)!=1 or read(GPU/'vendor')!='0x1002' or read(GPU/'device')!='0x744c':
        raise RuntimeError('Unexpected Radeon or power interface')
    p=paths[0];before=read(p)
    if read(p.parent/'pwm1_enable')!='2' or read(GPU/'power_dpm_force_performance_level')!='auto':
        raise RuntimeError('Expected automatic GPU fans and clock mode')
    if before=='303000000' and apply:
        if read(p.parent/'power1_cap_min')!='272000000' or read(p.parent/'power1_cap_default')!='303000000':
            raise RuntimeError('Unexpected power range')
        print('Applying 272 W instead of 303 W for this boot.',flush=True)
        subprocess.run(['sudo','-n','/usr/bin/tee',str(p)],input='272000000\n',text=True,
            check=True,timeout=8,stdout=subprocess.DEVNULL)
    if read(p)!='272000000':raise RuntimeError('272 W required. Use --cap-272 only if currently at 303 W.')
    return before

class Kernel:
    def __init__(self,folder):
        self.folder=folder;self.bad=queue.Queue();self.first=None;self.p=None
    def start(self):
        self.p=subprocess.Popen(['journalctl','--no-pager','-q','-k','-b','-o','short-monotonic','-n','0','-f'],
            stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,text=True,errors='replace')
        def follow():
            for line in self.p.stdout:
                if SERIOUS.search(line):self.bad.put(line.strip())
                if SERIOUS.search(line) or re.search('amdgpu|drm|AER:',line,re.I):
                    with (self.folder/'kernel-live.txt').open('a') as f:
                        f.write(line[:1200]);f.flush();os.fsync(f.fileno())
        self.reader=threading.Thread(target=follow,daemon=True);self.reader.start()
        boot=cmd('journalctl','-q','-k','-b','-o','short-monotonic','--no-pager')
        if not boot:raise RuntimeError('No boot logs')
        selected=[l for l in boot.splitlines() if SERIOUS.search(l) or re.search('amdgpu|AER:|MCE:|EDAC',l,re.I)]
        (self.folder/'boot-check.txt').write_text('\n'.join(selected[-240:]))
        self.first=next((l for l in selected if SERIOUS.search(l)),None)
        self.check()
    def check(self):
        if not self.first and not self.bad.empty():self.first=self.bad.get()
        if self.first:raise RuntimeError('Kernel fault: '+self.first)
        if self.p.poll() is not None or not self.reader.is_alive():raise RuntimeError('Kernel observer stopped')
    def close(self):
        if self.p is not None and self.p.poll() is None:self.p.terminate()

FIELDS=["a_inicial","b_inicial","a_final","b_final"]
def chat(goal,v):
    prompt,gold,info=original_chat(dict(variant=v,target=round(goal/.936)+1100),SEED)
    lines=prompt[len(INTRO):-len(END)].splitlines()
    return lines,gold["topics"]

def evidence_map(topics):
    return {t[f+"_id"]:(k,f,t[f]) for k,t in topics.items() for f in FIELDS}

def flat(topics,ids):
    result={}
    for ident,(key,field,stance) in evidence_map(topics).items():
        if ident in ids: result[key+"."+field]=stance+"@"+ident
    return result

QUESTIONS="\n".join(f"{k}: {t[0]}" for k,t in TOPICS.items())
def extract_prompt(lines,fields):
    return ("Lee el chat en orden. Ana=a y Luis=b. Extrae solo posturas propias explícitas, no menciones. "
        "Para cada tema y cada campo solicitado devuelve una cadena si@Mxxxxx o no@Mxxxxx, "
        "con la postura respecto de la pregunta y el ID exacto que la expresa. Inicial=primera, final=última. "
        "Si falta evidencia para un campo, usa unknown. Devuelve solo un objeto JSON PLANO, "
        "con claves formadas por el nombre del tema, un punto y el campo, por ejemplo mentira_por_dano.a_inicial. "
        "Incluye todas las combinaciones de temas y los siguientes campos: "+", ".join(fields)+
        ".\n"+QUESTIONS+"\nCHAT:\n"+"\n".join(lines))

# Keep the measured campaign-67 prompts byte-for-byte identical for the budget comparison.
HASHES={6001: '06941d296e7420f53b85a14a9a8e60be33b155a140d43ce10288cb409f336da6', 6008: '8a91c7bdd63b38af8fc1217d9b13047108645087bf417df01a7c3730f7c306d5', 6012: '2118cc4ea9e3b28400214a6d47cab4120e815e8562f446091e24d2222204ccbc'}
HASHES.update({6800: 'c91d5f833f580f83d65c41a07f6752641e5d467077be113401fd8be7f3150ead', 6001: '06941d296e7420f53b85a14a9a8e60be33b155a140d43ce10288cb409f336da6', 6802: '963fcefab81be28408aa044d46079709951941d1e26c7987976250e9bc130e35', 6803: 'd9c58dd59b4829c921c1ed25d43d6f0b464a7b8d3f69a19473bca2cf1d07af81', 6804: 'c553cc42337d7ce95f4d85a95f6a5100a0b7d5b74c796272e6fbe38322d8a237', 6811: 'df48f93017d64bb4c03dc197f1df7189d6793379b859fe4f6c1be232732dd7c5', 6812: '9c0e5a73d0befa91e7a42547c10ede4732bd12ed630e21d6f5690a003d4b8522', 6813: '48a67b86a237bb9870d248fcbe128f50e467f28b447e1c855684a68b1a2fcbcb', 6814: 'dbb3257fafa11992dd518a3d3192c1fd3edb7f74f104d0dca749070245889496', 6012: '2118cc4ea9e3b28400214a6d47cab4120e815e8562f446091e24d2222204ccbc'})
ALL_GROUPS=['96k-medium','96k-budgets','96k-xhigh','128k-probes']
GROUPS=ALL_GROUPS[:2]
def plan(name):
    cases=[]
    def add(goal,v,mode,cap,ctx=98304):
        cases.append(dict(phase='B',context=ctx,target=goal,input_goal=goal,
            occupancy=round(100*goal/ctx),output=cap,think=mode,variant=v,
            kind='single',minutes=0,gpu_layers=None,task='whole',temperature=0,seed=SEED))
    if name=='96k-medium':
        add(7000,6800,False,2048)
        for offset in (0,10):
            for j,g in enumerate((40000,50000,60000,67000)):
                add(g,6001 if j==0 and offset==0 else 6801+j+offset,'medium',12288)
    elif name=='96k-budgets':
        for v,g,caps in [(6012,30000,[20480,24576,32768]),
                         (6001,40000,[24576,32768,20480]),
                         (6008,40000,[32768,20480,24576])]:
            for cap in caps:add(g,v,'xhigh',cap)
    elif name=='96k-xhigh':
        for g,v,cap in [(50000,6802,32768),(60000,6803,32768),(67000,6804,24576)]:
            add(g,v,'xhigh',cap)
    elif name=='128k-probes':
        for g,v in [(7000,6800),(67000,6804),(80000,6901),(96000,6902)]:
            add(g,v,False if g==7000 else 'medium',2048 if g==7000 else 12288,131072)
    else:raise ValueError(name)
    if GROUPS!=ALL_GROUPS and name=="96k-budgets":return cases[:2]
    return cases

def task_data(case,records):
    goal,v=case['input_goal'],case['variant']
    lines,topics=chat(goal,v)
    text=extract_prompt(lines,FIELDS)
    gold=flat(topics,{s[:6] for s in lines})
    est=estimate(text)
    digest=hashlib.sha256(text.encode()).hexdigest()
    if v in HASHES and digest!=HASHES[v]:raise ValueError('Prompt differs from archived benchmark')
    if len(gold)!=32 or est+case['output']+1024>case['context']:
        raise ValueError(f'Prompt reserve or answer key invalid for {v}, {est} tokens')
    return text,dict(gold=gold),dict(estimated_input=est,prompt_sha256=digest)

def score_case(c,answer,expected,records):
    try:obj=json.loads(answer,object_pairs_hook=strict_object)
    except (ValueError,TypeError,RecursionError):obj=None
    valid=isinstance(obj,dict)
    if not valid:obj={}
    gold=expected['gold']
    strict=[k for k,v in gold.items() if obj.get(k)!=v]
    normalized={k:re.sub(r'^sí(?=@M[0-9]{5}$)','si',v) if isinstance(v,str) else v for k,v in obj.items()}
    wrong=[k for k,v in gold.items() if normalized.get(k)!=v]
    fmt=valid and set(obj)==set(gold)
    n=len(gold)
    return dict(parsed=obj,valid_object=valid,format_ok=fmt,correct_fields=n-len(wrong),
         total_fields=n,accuracy=1-len(wrong)/n,perfect=fmt and not wrong,wrong_keys=wrong,
         exact_schema_match=fmt and not strict,accent_fixes=len(strict)-len(wrong))

def limit(c):
    return math.ceil(75+c['input_goal']/340+c['output']/37)

class QualityFailure(RuntimeError):pass

def pack(folder,report=None):
    dst=folder.with_suffix('.tar.gz')
    archive_group(folder,dst,report)
    return dst

def recover(folder):
    folder=folder.resolve()
    if folder.parent.parent != SUITES_DIR or not folder.parent.name.startswith("qwen-large-"):raise ValueError("Select a qwen-large-* directory under results/suites")
    state=json.loads((folder/'status.json').read_text())
    cid=int(state['campaign'])
    db_export(cid,folder/'recovered-rows.json')
    boot=state['boot'].replace('-','')
    if re.fullmatch('[a-f0-9]{32}',boot):
        try:
            lines=cmd('journalctl','--no-pager','-q','-k','-b',boot,'-o','short-monotonic','-n','450')
            (folder/'recovered-kernel.txt').write_text('\n'.join(l for l in lines.splitlines() if SERIOUS.search(l) or re.search('amdgpu|AER:|drm|watchdog',l,re.I)))
        except Exception as exc:(folder/'recovery-note.txt').write_text(str(exc))
    print("Recovered:",pack(folder,Path('results')/f'campaign-{cid}'))


# The project's safety monitor intentionally includes 120 seconds of history.
# Collect allocation evidence independently, using the current boot's monotonic clock.
KV_LINE=re.compile(r'(\d+) cells,\s*16 layers,.*?K \((\w+)\).*?V \((\w+)\)')
def ollama_journal(*flags):
    out=subprocess.check_output(['journalctl','--no-pager','-q','-b','-o','json',
        '--output-fields=MESSAGE,_SYSTEMD_UNIT,_COMM',*flags,
        '_SYSTEMD_UNIT=ollama.service','+','_COMM=ollama'],text=True,timeout=8)
    return [json.loads(line) for line in out.splitlines() if line.strip()]

def begin_load():
    rows=ollama_journal('-n','1')
    if not rows or not rows[-1].get('__CURSOR'):
        raise RuntimeError("Cannot get Ollama journal cursor before load")
    boot=read('/proc/sys/kernel/random/boot_id').replace('-','').lower()
    return dict(cursor=rows[-1]['__CURSOR'],boot=boot,since_us=time.monotonic_ns()//1000)

def kv_evidence(rows,mark):
    values=[]
    for row in rows:
        if row['_BOOT_ID'].replace('-','').lower()!=mark['boot']:
            raise RuntimeError("Boot changed during cache verification")
        if int(row['__MONOTONIC_TIMESTAMP'])<mark['since_us']:continue
        match=KV_LINE.search(str(row.get('MESSAGE','')))
        if match:values.append(match.groups())
    return values

def verify_load(mark,ctx,kv,wait):
    for delay in (.3,.7,1,2,2):
        wait(delay)
        rows=ollama_journal('--after-cursor='+mark['cursor'])
        seen=kv_evidence(rows,mark)
        if seen:
            if any(row!=(str(ctx),kv,kv) for row in seen):
                raise RuntimeError(f'Conflicting allocation during fresh load. Expected {ctx}/{kv}, saw {seen[:4]}')
            return seen
    raise RuntimeError(f'No fresh main KV allocation for {ctx}/{kv} after the request started')

def check_kv_filter():
    mark={'boot':'b','since_us':100}
    def event(t,kv,layers=16):
        return dict(_BOOT_ID='b',__MONOTONIC_TIMESTAMP=str(t),
            MESSAGE=f'llama_kv_cache: size = 544 MiB ( 16384 cells,  {layers} layers, 1/1 seqs), K ({kv}): 272 MiB, V ({kv}): 272 MiB')
    old=event(90,'q4_0')
    main=event(110,'q8_0')
    draft=event(112,'f16',1)
    assert kv_evidence([old,main,draft],mark)==[('16384','q8_0','q8_0')]
    assert not kv_evidence([old,draft],mark)
    assert len(kv_evidence([main,event(111,'q4_0')],mark))==2

def selftest(verbose=True):
    check_kv_filter()
    for name in GROUPS:
        if verbose:print(name)
        for c in plan(name):
            text,exp,info=task_data(c,[])
            good=json.dumps(exp['gold'],ensure_ascii=False)
            accent=good.replace('si@','sí@')
            assert score_case(c,accent,exp,[])['perfect']
            assert not score_case(c,accent.replace('@M','@X'),exp,[])['perfect']
            assert not score_case(c,'{}',exp,[])['perfect']
            if verbose:print("  ctx={context} input~{input_goal} think={think} cap={output} v={variant}".format(**c),info['estimated_input'])
    count=sum(len(plan(n)) for n in GROUPS)
    assert count==(25 if GROUPS==ALL_GROUPS else 11)
    print(f"Verified {count} planned cases, scoring and reference hashes. No inference during this check.",flush=True)

def run_locked(cfg,meta,folder,kernel,start,deadline,name,speeds):
    kv="q4_0"
    from ollabench import runner
    from ollabench.store import Store
    from ollabench.report import generate
    db=Store('results/bench.sqlite');runner.recover(db)
    cases=plan(name)
    notes=[f"BIOS 4.43 replay, DDR5-{speeds[0]}. GPU-only inference. A failed quality score alone is not a hardware fault.",
           "Corrected affirmative accent only. Raw strict schema results kept.",
           "Context selection and free VRAM thresholds apply only to this block."]
    cid=db.create("full",asdict(cfg),meta,cases,notes)
    report=Path('results')/f'campaign-{cid}'
    records=[];primary=None
    state=dict(campaign=cid,state='running',boot=read('/proc/sys/kernel/random/boot_id'),start=stamp(),
        group=name,ram_mt_s=speeds,kv=kv,stage='idle',active=None,completed_requests=0,secondary=[],skipped=[],quality_failures=0)
    print(f"Campaign {cid}. Archive: {folder}.tar.gz",flush=True)
    old_task,old_eval=runner.task,runner.evaluate
    eng=runner.Runner(cfg,db,cid,meta)
    orig_check=eng.monitor.check
    last_disk=[0.0]
    # Outer timeout bounds the entire process. Reserve time for collecting and packing results.
    state["budget_seconds"]=int(deadline-start)
    state.update(cooldowns=[],vram_warn_gib=cfg.vram_warn_gib,vram_critical_gib=cfg.vram_critical_gib)
    state["cache_request"]=kv
    def guarded():
        kernel.check();orig_check()
        if now()>=deadline:raise TimeoutError("Time limit reached. Screen incomplete.")
        if now()-last_disk[0]>.25:
            last_disk[0]=now()
            data=json.loads(eng.monitor.latest()['data'])
            if not isinstance(data.get('vram_total'),int) or not isinstance(data.get('vram'),int):
                raise RuntimeError("Missing VRAM telemetry")
            if data['vram_total']-data['vram']<=cfg.vram_critical_gib*2**30:
                raise RuntimeError("Free VRAM reached the stop threshold")
            if not isinstance(data.get('cpu_temp_c'),(int,float)) or not math.isfinite(data['cpu_temp_c']):
                raise RuntimeError('Missing CPU temperature')
            if data['cpu_temp_c']>=85:raise RuntimeError('CPU reached 85 C')
            if data.get('placement') in ('cpu','mixed'):raise RuntimeError('CPU or partial offload observed')
            if shutil.disk_usage(folder).free<512*1024**2:raise RuntimeError('Low disk space')
    eng.monitor.check=guarded
    def wait(seconds,cool=False):
        begin=now()
        while True:
            guarded()
            d=json.loads(eng.monitor.latest()['data'])
            if now()-begin>=seconds:
                if not cool or all(isinstance(d.get(k),(float,int)) and d[k]<=v for k,v in
                       [('gpu_edge_c',50),('gpu_junction_c',60),('gpu_mem_c',65)]):
                    if cool:state['cooldowns'].append(dict(seconds=round(now()-begin,1),time=stamp(),
                        temps={k:d.get(k) for k in ('gpu_edge_c','gpu_junction_c','gpu_mem_c')}))
                    return
            if cool and now()-begin>max(seconds,120):raise RuntimeError('Cooling targets not reached')
            time.sleep(.5)
    def checkpoint():
        state['elapsed_s']=round(now()-start,1)
        atomic_json(folder/'status.json',state)
        atomic_json(folder/'measurements.json',records)
        overview={}
        for r in records:
            c=r['case']
            key=f"{c['task']} ctx={c['context']} mode={c['think']} cap={c['output']} temp={c['temperature']} target={c['input_goal']}"
            counts=overview.setdefault(key,dict(n=0,perfect=0,correct_fields=0,total_fields=0,at_limit=0,elapsed_s=0))
            counts['n']+=1
            counts['perfect']+=int(r['perfect'])
            counts['at_limit']+=int(r['outcome']=='budget_exhausted')
            for k in ('correct_fields','total_fields','elapsed_s'):counts[k]+=r[k] or 0
        atomic_json(folder/'scorecard.json',overview)
        rows=[dict(x) for x in db.sql('SELECT * FROM samples WHERE campaign=? ORDER BY id DESC LIMIT 150',(cid,))]
        atomic_json(folder/'latest-samples.json',rows[::-1])
        pack(folder)
    # Persist each transition separately so a reboot during release leaves a marker.
    def mark(stage,**extra):
        note=dict(stage=stage,completed=state['completed_requests'],time_ns=time.time_ns(),
                  uptime_s=now(),**extra)
        state.update(stage=stage,last_transition=note)
        atomic_json(folder/'status.json',state)
        with (folder/'transitions.jsonl').open('a') as out:
            out.write(json.dumps(note)+'\n')
            out.flush()
            os.fsync(out.fileno())
        fsync_dir(folder)
        print(stamp(),stage,extra,flush=True)
    def release_checked():
        guarded()
        if not eng.owned:raise RuntimeError("Cannot establish runner ownership before release")
        mark("unload_begin")
        eng.release()
        mark("unload_returned")
        kernel.check()
        row=db.sql("SELECT r.id, u.verified FROM requests r LEFT JOIN releases u ON u.campaign=r.campaign AND u.request=r.id WHERE r.campaign=? ORDER BY r.id DESC LIMIT 1",(cid,)).fetchone()
        if not row or row[1]!=1:raise RuntimeError("Missing verified release for last request")
        if local_models():raise RuntimeError("Ollama still has a loaded model after release")
        mark("unload_verified",request=row[0])
    state['cache_log']=[]
    load_marks=[]
    old_stream=runner.stream
    def stream(client,payload,stats,monitor):
        c=state['active']['case']
        payload['options'].update(temperature=c['temperature'],seed=c['seed'])
        if stats['start_type']=='cold':
            load_marks.append(begin_load())
        return old_stream(client,payload,stats,monitor)
    def make_task(c,seed):
        return prepared
    def evaluate(c,stats,gold):
        err=None
        try:old_eval(c,stats,{})
        except RuntimeError as exc:
            if str(exc)!='budget exhausted during reasoning':raise
            err=str(exc)
        outcome=completion_status(c,stats,err)
        r=score_case(c,stats.get("answer",""),gold,records)
        trace=bool(stats.get("reasoning_chars"))==(c["think"] is not False)
        r.update(case=c,outcome=outcome,trace_ok=trace,expected=gold,
                 perfect=r['perfect'] and outcome=='complete' and trace,**{k:stats.get(k) for k in
            ('start_type','prompt_sha256','elapsed_s','prompt_eval_count','prompt_eval_cached_count',
             'eval_count','generation_tps','prompt_tps','first_final_s','placement','done_reason','answer',
             'reasoning_chars','final_chars','load_s','effective_context')})
        records.append(r)
        stats.update(correct=r['perfect'],score=5 if r['perfect'] else min(4,int(5*r["accuracy"])))
        if not r['perfect']:raise QualityFailure('Verified response with quality mismatch or output limit')
    db.state(cid,'running')
    runner.task,runner.evaluate=make_task,evaluate
    runner.stream=stream
    try:
        atomic_json(folder/'plan.json',cases)
        checkpoint()
        eng.monitor.start()
        wait(10,True)
        for step,c in enumerate(cases):
            guarded()
            if now()+limit(c)+45>deadline:raise TimeoutError("Insufficient suite time to start next request")
            if step:
                release_checked()
                mark('cooling')
                wait(40,True)
            prepared=task_data(c,records)
            eng.cfg=eng.client.cfg=replace(cfg,request_seconds=limit(c))
            d=json.loads(eng.monitor.latest()['data'])
            state.update(stage='request',active=dict(step=step,case=c,time=stamp(),timeout=limit(c),
                prompt_sha256=prepared[2]['prompt_sha256'],chrome=chrome(),
                initial={k:d.get(k) for k in ('gpu_edge_c','gpu_junction_c','gpu_mem_c','vram','ram_available')}))
            (folder/'prompts').mkdir(exist_ok=True)
            prompt_file=folder/'prompts'/(prepared[2]['prompt_sha256']+'.txt')
            if not prompt_file.exists():prompt_file.write_text(prepared[0])
            checkpoint()
            print(f"{stamp()} {name} {kv} {c['task']} v{c['variant']}",flush=True)
            try:eng.request(c,step,0)
            except QualityFailure:
                row=db.sql("SELECT state FROM requests WHERE campaign=? AND step=? AND seq=?",(cid,step,0)).fetchone()
                if not row or row[0]!='failed':raise RuntimeError('Quality failure was not persisted')
                state['quality_failures']+=1
            guarded()
            if records[-1]['start_type']!='cold':raise RuntimeError('Expected cold start')
            record=records[-1];record['start']=state['active'];record['end_memory']=chrome()
            state['completed_requests']+=1;state['active']=None
            mark('request_finished',output=record['eval_count'],outcome=record['outcome'])
            state['perfect']=sum(r['perfect'] for r in records)
            state['answers_at_limit']=sum(r['outcome']=='budget_exhausted' for r in records)
            checkpoint()
            if record["start_type"]=="cold":
                evidence=verify_load(load_marks[-1],c['context'],kv,wait)
                record['load_monotonic_us']=load_marks[-1]['since_us']
                record['verified_kv']=evidence
                state['cache_log'].extend(evidence)
                mark('kv_verified')
                print(f"Verified fresh KV allocation {kv}, {c['context']} cells.",flush=True)
                checkpoint()
            elif not state['cache_log']:
                raise RuntimeError("Missing verified cold start")
            if step==0 and name in ('96k-medium','128k-probes') and (record['outcome']!='complete' or not record['format_ok']):
                raise RuntimeError('Short verification failed. No further tests at this size.')
        release_checked()
        mark('post-unload')
        wait(40 if name=='96k-budgets' else 30,True)
        mark('cooldown_finished')
        if len(records)!=len(cases) or len(load_marks)!=len(cases):raise RuntimeError('Missing cases or cold starts')
        # Include later unexpected allocations while the model was resident.
        first=load_marks[0]
        audit=kv_evidence(ollama_journal('--after-cursor='+first['cursor']),first)
        state['cache_audit']=audit
        if any(a!=kv or b!=kv for _,a,b in audit) or len(audit)<len(load_marks):
            raise RuntimeError('Missing or conflicting fresh allocations in final check')
        if {r['case']['context'] for r in records}-{int(x[0]) for x in audit}:
            raise RuntimeError('Missing context allocation record')
        state.update(state='completed',hardware_screen='no stop detected',stage='export')
    except BaseException as exc:
        primary=str(exc) or type(exc).__name__
        state['hardware_screen']='interrupted or faulted'
        state.update(state='failed',primary_error=primary)
        print("STOP:",primary,flush=True)
        try:checkpoint()
        except BaseException as err:state['secondary'].append('checkpoint: '+str(err))
        # Never probe a wedged GPU or issue a second request after loss of bus.
        if kernel.first or SERIOUS.search(primary) or 'Journal alert' in primary or 'Resource samples stale' in primary:
            state['unload']='unverified; no further API requests on hardware fault'
        elif eng.owned or state['stage'] in ('unload_begin','unload_returned'):
            state['unload']='unverified after interruption; no automatic retry'
    finally:
        runner.task,runner.evaluate,runner.stream=old_task,old_eval,old_stream
        try:eng.monitor.close()
        except BaseException as err:state['secondary'].append('monitor: '+str(err))
        if not kernel.first and not kernel.bad.empty():kernel.first=kernel.bad.get()
        if kernel.first:state['first_kernel_error']=kernel.first
        if kernel.first and not primary:
            primary=kernel.first;state.update(state='failed',primary_error=primary,hardware_screen='failed')
        db.state(cid,'completed' if state['state']=='completed' else 'failed',primary or state.get('reason'))
        checkpoint()
        for label,op in [('database',lambda:db_export(cid,folder/'database-rows.json')),
                         ('report',lambda:generate(db,cid,'results'))]:
            try:op()
            except Exception as exc:state['secondary'].append(label+': '+str(exc))
        if not primary:
            try:atomic_json(folder/'after.json',inventory())
            except Exception as exc:state['secondary'].append('inventory: '+str(exc))
        state['finished']=stamp()
        state['elapsed_s']=round(now()-start,1)
        atomic_json(folder/'status.json',state)
        print('Send:',pack(folder,report),flush=True)
    print(state['state'],state['completed_requests'],'terminal requests,',state['quality_failures'],'quality or budget failures.',flush=True)
    return int(state['state']!='completed' or bool(state['secondary']))


def bundle(suite):
    suite=suite.resolve()
    if suite.parent != SUITES_DIR or not suite.name.startswith("qwen-large-"):
        raise ValueError("Select the qwen-large-* directory under results/suites")
    parts=sorted(suite.glob('[0-9][0-9]-*.tar.gz'))
    if not parts:raise RuntimeError('No block archives available')
    target=suite/'large-results.tar.gz'
    temp=suite/'large-results.tar.gz.tmp'
    overview=[json.loads(p.read_text()) for p in sorted(suite.glob('[0-9][0-9]-*/status.json'))]
    atomic_json(suite/'overview.json',overview)
    with tarfile.open(temp,'w:gz',compresslevel=1) as t:
        for part in parts+[suite/'launch.json',suite/'overview.json',suite/'qwen_large.py']:
            if part.is_file():t.add(part,arcname=part.name,recursive=False)
    with temp.open('rb') as f:os.fsync(f.fileno())
    with gzip.open(temp,'rb') as f:
        while f.read(1024**2):pass
    with tarfile.open(temp,'r:gz') as t:
        if not {p.name for p in parts}.issubset(t.getnames()):
            raise RuntimeError("Bundle verification failed")
    os.replace(temp,target);fsync_dir(suite)
    print("Combined results:",target,flush=True)

def block_cfg(cfg,name):
    if name=='128k-probes':return replace(cfg,vram_warn_gib=1.5,vram_critical_gib=1)
    return cfg

def block(suite,idx,deadline,speeds):
    name=GROUPS[idx];folder=suite/f"{idx+1:02d}-{name}";folder.mkdir()
    kernel=Kernel(folder)
    try:
        kernel.start()
        base,_,meta=precheck()
        cfg=block_cfg(base,name)
        before=inventory()
        before.update(setup=check_setup(),ram_mt_s=speeds)
        atomic_json(folder/'before.json',before)
        shutil.copyfile(__file__,folder/'runner-copy.py')
        shutil.copyfile('configs/benchmark-c19.toml',folder/'benchmark-c19.toml')
        print(f"{stamp()} {name} free VRAM warn/stop {cfg.vram_warn_gib}/{cfg.vram_critical_gib} GiB",flush=True)
        return run_locked(cfg,meta,folder,kernel,now(),deadline,name,speeds)
    except BaseException as e:
        atomic_json(folder/'error.json',dict(error=str(e),time=stamp()))
        if not (folder/'status.json').exists():
            atomic_json(folder/'status.json',dict(state='setup failed',group=name,error=str(e)))
        pack(folder)
        raise
    finally:
        kernel.close()
        bundle(suite)

def main():
    os.umask(0o077)
    signal.signal(signal.SIGTERM,signal.default_int_handler)
    p=argparse.ArgumentParser(description=__doc__,allow_abbrev=False)
    m=p.add_mutually_exclusive_group(required=True)
    m.add_argument('--plan',action='store_true')
    m.add_argument('--check',action='store_true',help='Preflight only. No inference or setting changes.')
    m.add_argument('--run',action='store_true',help='Supervised replay in a new results directory')
    p.add_argument('--full',action='store_true',help='Select original 25 cases including 128K instead of the 11-case replay')
    m.add_argument('--recover',type=Path)
    p.add_argument('--allow-large',action='store_true')
    p.add_argument('--cap-272',action='store_true',help='Apply 272 W for this Ubuntu boot if currently at 303 W')
    p.add_argument('--inhibited',action='store_true',help=argparse.SUPPRESS)
    args=p.parse_args()
    global GROUPS
    GROUPS=ALL_GROUPS if args.full else ALL_GROUPS[:2]
    if args.plan:selftest();return 0
    if os.geteuid()==0:raise SystemExit("Launch with ordinary user permissions. Do not sudo python.")
    if sys.prefix==sys.base_prefix or not Path('results/bench.sqlite').exists():
        raise SystemExit('Activate .venv in ~/Projects/BenchmarkQwen3827B first')
    sys.path.insert(0,str(Path.cwd()))
    from ollabench.store import lock
    if args.recover:
        suite=args.recover.resolve()
        if suite.parent != SUITES_DIR or not suite.name.startswith('qwen-large-'):p.error("Use a qwen-large-* results directory")
        with lock():
            for f in sorted(suite.glob('*/status.json')):
                state=json.loads(f.read_text())
                if state.get('campaign') and state.get('state')!='completed':recover(f.parent)
            bundle(suite)
        return 0
    if args.run and not args.allow_large:p.error('--run requires --allow-large')
    if args.check and args.cap_272:p.error('--check never changes the power cap')
    if args.run and not args.inhibited:
        os.execvp('timeout',['timeout','--signal=INT','--kill-after=45s','250m','systemd-inhibit',
          '--what=sleep:idle','--mode=block','--why=Ollama large-context test',sys.executable,'-u',
          str(Path(__file__).resolve()),*sys.argv[1:],'--inhibited'])
    selftest(False)
    with lock():
        bios=validate_boot()
        precheck()
        subprocess.run(["sudo","-v"],check=True)
        speeds=memory_check()
        print('RAM MT/s:',speeds,'(original run: 5200)',flush=True)
        cap=ensure_cap(args.cap_272)
        setup=check_setup()
        print('Verified 272 W, automatic GPU cooling, local Ollama and configuration.',flush=True)
        if args.check:
            print('Preflight passed. No inference.')
            return 0
        SUITES_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
        suite=Path(tempfile.mkdtemp(prefix='qwen-large-bios443-'+datetime.datetime.now().strftime('%Y%m%d-%H%M%S')+'-',dir=SUITES_DIR))
        print('Directory:',suite,flush=True)
        shutil.copyfile(__file__,suite/'qwen_large.py')
        atomic_json(suite/'launch.json',dict(start=stamp(),original_power_cap=cap,ram_mt_s=speeds,
            setup=setup,bios=bios,full=args.full,groups=GROUPS,boot=read('/proc/sys/kernel/random/boot_id')))
        deadline=now()+245*60
        for idx,name in enumerate(GROUPS):
            if block(suite,idx,deadline,speeds):return 1
        print('Selected blocks finished. No automatic shutdown.',flush=True)
    return 0
if __name__=='__main__':
    try:sys.exit(main())
    except KeyboardInterrupt:sys.exit('Interrupted. Check status and Ollama before retrying.')
    except Exception as exc:sys.exit(f'STOP: {exc}')
