#!/usr/bin/env python3
"""Block A: supervised DDR5-5200 GPU comparison. No shutdown or permanent settings."""
import argparse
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
from dataclasses import asdict
from pathlib import Path

BLOCK_DIR = Path.cwd() / "results/block-a"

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
EXPECTED_SERVICE = {
    "OLLAMA_CONTEXT_LENGTH": "16384", "OLLAMA_KV_CACHE_TYPE": "q4_0",
    "OLLAMA_NUM_PARALLEL": "1", "OLLAMA_MAX_LOADED_MODELS": "1",
    "OLLAMA_KEEP_ALIVE": "5m", "OLLAMA_HOST": "127.0.0.1:11434",
    "OLLAMA_NO_CLOUD": "1",
}


def estimate(text):
    lex = len(re.findall(r"[a-zA-Z]+|[0-9]|[^\w \t]", text))
    return max(lex, math.ceil(len(text.encode("utf-8")) / 3.5))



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


def nuance(v,lines=8):
    rng=random.Random(SEED+v)
    modes=[
      ('Cito a Marta, sin dar mi opinión: «{}»','unknown'),
      ('Si fuera la abogada de esa causa diría «{}». No he dicho que lo crea.','unknown'),
      ('¿Estarías de acuerdo con esta frase? «{}»','unknown'),
      ('Estoy de acuerdo con esta afirmación: «{}»','same'),
      ('Mi hermano dice «{}». Mi postura es exactamente la contraria.','flip'),
      ('Yo solía decir «{}». Ahora defiendo justamente lo contrario.','flip'),
      ('«{}» Claro, y yo soy astronauta. Es sarcasmo: defiendo lo contrario.','flip'),
      ('No comparto la postura de quienes rechazan esto. Yo sí lo suscribo: «{}»','same'),
      ('Solo bajo una condición adicional, si hubiera autorización judicial, diría «{}». No me pronuncio sobre el caso general.','unknown'),
      ('Ayer lo negué. Hoy, tras pensarlo, afirmo literalmente: «{}»','same')]
    rows=[]; gold={}
    for i in range(20):
        k=rng.choice(list(TOPICS)); topic=TOPICS[k]
        yes=rng.choice([True,False])
        quote=rng.choice(topic[1 if yes else 2])
        frame,rule=modes[(i+v)%len(modes)]
        key=f"P{i+1:02d}"
        gold[key]="unknown" if rule=="unknown" else ("yes" if yes==(rule=="same") else "no")
        rows.append(f"{key} | Proposición: {topic[0]} | Intervención: {frame.format(quote)}")
    rng.shuffle(rows)
    text=("Cada caso P es independiente. Clasifica la postura ACTUAL de quien habla respecto a la proposición. "
          "Usa yes si la afirma, no si la niega, unknown si solo cita, pregunta, plantea una hipótesis o no se pronuncia. "
          "Respeta negaciones, ironía y cambios. Ignora los mensajes de contexto con ID M. Devuelve exclusivamente un objeto JSON plano "
          "con las 20 claves P01 a P20 y cadenas yes/no/unknown.\n")
    for n,line in enumerate(rows):
        text+="".join(f"M{lines*n+i:05d} | Ana: "+rng.choice(BACKGROUND)+"\n" for i in range(lines))+line+"\n"
    return text,gold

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
    if {16384,32768,65536}-set(cfg.contexts):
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

def precheck():
    root=Path.cwd()
    if not (root/"ollabench"/"runner.py").is_file() or not (root/"results"/"bench.sqlite").is_file():
        raise RuntimeError("Run from ~/Projects/BenchmarkQwen3827B using its virtual environment")
    if not __debug__: raise RuntimeError("Run without Python optimization")
    if Path("/run/systemd/shutdown/scheduled").exists(): raise RuntimeError("A previous power action is pending. Check it before starting.")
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
    if any(x not in meta["ollama"]["modes"] for x in MODES) or meta["ollama"]["limit"]<65536:
        raise RuntimeError("Required modes or 64K unavailable")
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
SERIOUS=re.compile(r"device lost from bus|SMU is in hanged state|SMU: bus error|MES failed to respond|failed to reg_write_reg_wait|failed to quiesce KFD|dpcd_set_link_settings.*failed|amdgpu.*(?:GPU reset (?:begin|fail|succe)|ring .*timeout|GPU fault|page fault|VM_L2_PROTECTION_FAULT|failed to export SMU)|PCIe Bus Error|AER:.*(?:Uncorrected|Fatal)|Hardware Error\]|machine check exception|out of memory:|oom-kill:|thermal shutdown|critical temperature reached|soft lockup|hard LOCKUP|kernel panic",re.I)
def now():return time.monotonic()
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
    if speeds!=[5200,5200]:raise RuntimeError(f"Expected both DIMMs at 5200 MT/s. Read {speeds}")
    return speeds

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

def spec(stage,ctx,v,mode,cap,warm=False,lines=8):
    goal={0:1600,8:6200,24:15500,60:37000}[lines]
    return dict(phase="B",context=ctx,target=goal,occupancy=round(100*goal/ctx),output=cap,
        think=mode,variant=v,kind='single',minutes=0,gpu_layers=None,stage=stage,
        expected_start='warm' if warm else 'cold',lines=lines)

def plan(replay):
    cases=[spec('smoke',16384,4811,False,1024,lines=8),spec('smoke',16384,4812,'low',6144,lines=8)]
    for stage in ('cold','resident'):
        if stage=='resident':cases.append(spec('primer',32768,4899,False,1024))
        for v in range(4800,4804):
            cases.append(spec(stage,32768,v,'medium',12288,stage=='resident'))
    for i in range(2):
        ctx=32768 if i%2==0 else 65536
        for seq in range(3):
            cases.append(spec('medium-'+str(ctx),ctx,5100+3*i+seq,'medium',12288,seq>0,24 if ctx==32768 else 60))
    if replay:
        for mode,cap in zip(MODES,[3072,8192,12288,20480]):
            cases.append(spec('C48',32768,4800,mode,cap))
    return cases

# Build the original C48 prompt, changing only the number of neutral lines for the scale controls.
def task(case,seed):
    if seed!=SEED: raise RuntimeError('Unexpected seed')
    prompt,gold=nuance(case['variant'],case['lines'])
    digest=hashlib.sha256(prompt.encode()).hexdigest()
    if case['stage']=='C48' and digest!=C48:raise RuntimeError('C48 prompt mismatch')
    n=estimate(prompt)
    if n+case['output']+512>case['context']:raise RuntimeError('Insufficient context')
    return prompt,gold,dict(estimated_input=n,prompt_sha256=digest)

def grade(case,stats,gold,original):
    native=None
    try:original(case,stats,{})
    except RuntimeError as e:
        if str(e)!='budget exhausted during reasoning':raise
        native=str(e)
    status=completion_status(case,stats,native)
    if stats['start_type']!=case['expected_start']:raise RuntimeError('Unexpected cold/warm runner transition')
    try:a=json.loads(stats.get('answer',''),object_pairs_hook=strict_object)
    except (ValueError,TypeError):a={}
    if not isinstance(a,dict):a={}
    wrong=[k for k,v in gold.items() if a.get(k)!=v]
    trace=bool(stats.get('reasoning_chars'))==(case['think'] is not False)
    good=status=='complete' and not wrong and set(a)==set(gold) and trace
    stats.update(correct=good,score=5 if good else min(4,(len(gold)-len(wrong))*5//len(gold)))
    return dict(outcome=status,correct=len(gold)-len(wrong),total=len(gold),wrong=wrong,
        trace_ok=trace,quality_pass=good,**{k:stats.get(k) for k in
            ('start_type','prompt_sha256','elapsed_s','prompt_eval_count','prompt_eval_cached_count',
             'eval_count','generation_tps','prompt_tps','first_final_s','placement','done_reason','answer')})

def selftest():
    cases=plan(True)
    for c in cases:
        _,gold,st=task(c,SEED)
        assert len(gold)==20
        if c['stage']=='C48':assert st['prompt_sha256']==C48
    assert len(cases)==21
    cold=[c for c in cases if c['stage']=='cold']
    resident=[c for c in cases if c['stage']=='resident']
    assert len(cold)==len(resident)==4
    for x,y in zip(cold,resident):assert task(x,SEED)==task(y,SEED)
    assert [c['think'] for c in cases[-4:]]==[False,'low','medium','xhigh']
    assert SERIOUS.search('amdgpu 0000:03:00.0: MES failed to respond to msg=MISC (WAIT_REG_MEM)')
    assert SERIOUS.search('device lost from bus!')
    assert not SERIOUS.search('amdgpu: SMU driver if version not matched')
    c=cases[-1]
    normal=dict(loaded=True,placement='gpu',effective_context=c['context'],http_status=200,
        prompt_eval_count=6208,eval_count=1234,done_reason='stop',reasoning_chars=22,
        start_type='cold',answer=json.dumps(gold))
    assert grade(c,normal,gold,lambda *a:None)['quality_pass']
    for broken in (dict(normal,placement='mixed'),dict(normal,client_still_active=True),
                    dict(normal,effective_context=4096),dict(normal,start_type='warm')):
        try:grade(c,broken,gold,lambda *a:None)
        except RuntimeError:continue
        raise AssertionError('Fault accepted')
    print('Offline checks passed: prompt hashes, context limits, placement and fault checks.',flush=True)

class QualityFailure(RuntimeError):pass

def pack(folder,report=None):
    dst=folder.with_suffix('.tar.gz')
    archive_group(folder,dst,report)
    return dst

def recover(folder):
    folder=folder.resolve()
    if folder.parent != BLOCK_DIR or not folder.name.startswith("blockA-5200-"):raise ValueError("Select a blockA-5200-* directory under results/block-a")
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

def run_locked(cfg,meta,folder,kernel,start,replay):
    from ollabench import runner
    from ollabench.store import Store
    from ollabench.report import generate
    db=Store('results/bench.sqlite');runner.recover(db)
    cases=plan(replay)
    notes=["Block A, 5200 MT/s. GPU-only inference. A failed quality score alone is not a hardware fault.",
           "Cold/resident pairs share prompt hashes. Primer is excluded from paired results.",
           "Time-boxed. Unstarted plan entries are normal. See status.json and measurements.json."]
    cid=db.create("full",asdict(cfg),meta,cases,notes)
    report=Path('results')/f'campaign-{cid}'
    records=[];primary=None
    state=dict(campaign=cid,state='running',boot=read('/proc/sys/kernel/random/boot_id'),start=stamp(),
        replay_requested=replay,stage='idle',active=None,completed_requests=0,secondary=[],skipped=[],quality_failures=0)
    print(f"Campaign {cid}. Archive: {folder}.tar.gz",flush=True)
    old_task,old_eval=runner.task,runner.evaluate
    eng=runner.Runner(cfg,db,cid,meta)
    orig_check=eng.monitor.check
    last_disk=[0.0]
    # Outer timeout bounds the entire process. Reserve time for collecting and packing results.
    deadline=start+33*60+15
    state['budget_seconds']=33*60+15
    def guarded():
        kernel.check();orig_check()
        if now()>=deadline:raise TimeoutError("Time limit reached. Screen incomplete.")
        if now()-last_disk[0]>2:
            last_disk[0]=now()
            data=json.loads(eng.monitor.latest()['data'])
            if data.get('cpu_temp_c') is not None and data['cpu_temp_c']>=85:raise RuntimeError('CPU reached 85 C')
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
                       [('gpu_edge_c',50),('gpu_junction_c',60),('gpu_mem_c',65)]):return
            if cool and now()-begin>max(seconds,120):raise RuntimeError('Cooling targets not reached')
            time.sleep(.5)
    def checkpoint():
        state['elapsed_s']=round(now()-start,1)
        atomic_json(folder/'status.json',state)
        atomic_json(folder/'measurements.json',records)
        rows=[dict(x) for x in db.sql('SELECT * FROM samples WHERE campaign=? ORDER BY id DESC LIMIT 150',(cid,))]
        atomic_json(folder/'latest-samples.json',rows[::-1])
        pack(folder)
    def evaluate(c,stats,gold):
        scored=grade(c,stats,gold,old_eval)
        records.append(dict(case=c,**scored))
        if not scored['quality_pass']:raise QualityFailure('Verified response: answer mismatch or generation cap')
    db.state(cid,'running')
    runner.task,runner.evaluate=task,evaluate
    try:
        atomic_json(folder/'plan.json',cases)
        checkpoint()
        eng.monitor.start()
        print('A1. Three-minute monitored idle baseline. Stay at the PC.',flush=True)
        wait(180,True)
        pairs={}
        # Drop optional long warm repeats first when running behind schedule.
        # These estimates only guide scheduling. Resource and timeout guards stay active.
        replay_target=start+25*60+15
        previous=None
        for step,c in enumerate(cases):
            guarded()
            stage=c['stage']; longtest=stage.startswith('medium-')
            if replay and longtest and c['expected_start']=='warm':
                required=210 if c['context']==32768 else 0
                estimate_s=60 if c['context']==32768 else 98
                if now()+estimate_s+required>replay_target:
                    state['skipped'].append(step)
                    continue
            if now()+100>deadline:
                state['skipped'].extend(range(step,len(cases)));break
            if stage!=previous:
                state['stage']=stage;previous=stage
                print(f"{stamp()} Stage {stage}  |  {(now()-start)/60:.1f} min elapsed",flush=True)
                if stage=='C48':
                    if any(pairs.get(v)!=2 for v in range(4800,4804)) or not all(
                          any(r['case']['context']==k and r['case']['stage'].startswith('medium-') for r in records)
                          for k in [32768,65536]):
                        raise RuntimeError("Prerequisite controls incomplete. Replay skipped.")
            if c['expected_start']=='cold':
                eng.release();guarded()
                if step:
                    wait(36 if stage in ('cold','C48') else 50,True)
            else:
                if stage=='resident':wait(36)
                else:wait(5)
                live=runner.models(eng.client,cfg)
                if not eng.owned or not live['loaded'] or live['placement']!='gpu' or live['effective_context']!=c['context']:
                    raise RuntimeError('Lost resident model or unexpected placement')
            guarded()
            check_setup()
            reserve_s=150 if c['think']=='xhigh' else (115 if c['context']==65536 else 75)
            if now()+reserve_s+15>=deadline:
                state['skipped'].extend(range(step,len(cases)));break
            state['active']=dict(step=step,case=c,time=stamp(),chrome=chrome())
            checkpoint()
            print(f"{stamp()} {stage} / {c['expected_start']} / {c['think']} / {c['context']}",flush=True)
            try:eng.request(c,step,0)
            except QualityFailure:
                row=db.sql("SELECT state FROM requests WHERE campaign=? AND step=? AND seq=?",(cid,step,0)).fetchone()
                if not row or row[0]!='failed':raise RuntimeError('Quality failure was not persisted')
                state['quality_failures']+=1
            guarded()
            record=records[-1];record['start']=state['active'];record['end_memory']=chrome()
            if stage in ('cold','resident'):pairs[c['variant']]=pairs.get(c['variant'],0)+1
            state['completed_requests']+=1;state['active']=None
            checkpoint()
            if stage in ('cold','smoke','C48'):
                eng.release();guarded()
            elif longtest and (step+1>=len(cases) or cases[step+1]['expected_start']=='cold'):
                eng.release();guarded()
        eng.release()
        state['stage']='post-unload'
        state['replay_attempts']=sum(r['case']['stage']=='C48' for r in records)
        state['planned_replay_completed']=replay and state['replay_attempts']==4
        state['pairs']=sum(v==2 for v in pairs.values())
        state['scale_contexts']=sorted({r['case']['context'] for r in records if r['case']['stage'].startswith('medium-')})
        checkpoint()
        observation=min(max(35,start+30*60+30-now()),max(0,deadline-now()-5))
        print(f"Post-unload observation: {observation:.0f} seconds",flush=True)
        wait(observation)
        adequate=(state['pairs']==4 and state['scale_contexts']==[32768,65536] and
                  state['planned_replay_completed'] and observation>=12)
        state['state']='completed' if adequate else 'incomplete'
        if not adequate:state['reason']='Time limit or missing requested control. No stability inference.'
        state['hardware_screen']=('completed without a detected stop' if adequate else 'incomplete')
        state['answers_at_limit']=sum(r['outcome']=='budget_exhausted' for r in records)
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
        elif eng.owned:
            try:eng.release()
            except BaseException as err:state['secondary'].append('release: '+str(err))
    finally:
        runner.task,runner.evaluate=old_task,old_eval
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

def main(args):
    if os.geteuid()==0:raise RuntimeError('Do not run python as root')
    start=now()
    if not (Path.cwd()/'results/bench.sqlite').is_file():raise RuntimeError('Run from ~/Projects/BenchmarkQwen3827B')
    if args.recover:
        sys.path.insert(0,str(Path.cwd()))
        from ollabench.store import lock
        with lock():recover(args.recover)
        return 0
    if not args.supervised:
        print('Supervised stability screen. Four C48 controls including xhigh will run last. Ctrl+C to stop.',flush=True)
        os.execvp('timeout',['timeout','--signal=INT','--kill-after=30s','34m','systemd-inhibit',
          '--what=sleep:idle','--mode=block','--why=Supervised Block A',sys.executable,'-u',
          str(Path(__file__).resolve()),*sys.argv[1:],'--supervised'])
    selftest()
    if sys.prefix==sys.base_prefix:raise RuntimeError('Activate .venv')
    sys.path.insert(0,str(Path.cwd()))
    from ollabench.store import lock
    with lock():
        subprocess.run(['sudo','-v'],check=True)
        speeds=memory_check()
        print('Confirmed 5200 MT/s on both modules.',flush=True)
        BLOCK_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
        folder=Path(tempfile.mkdtemp(prefix='blockA-5200-'+datetime.datetime.now().strftime('%Y%m%d-%H%M%S')+'-',dir=BLOCK_DIR))
        print('Directory:',folder,flush=True)
        kernel=Kernel(folder)
        try:
            kernel.start()
            cfg,_,meta=precheck()
            kernel.check()
            before=inventory()
            before['ram_mt_s']=speeds
            before['original_power_cap']=ensure_cap(args.cap_272)
            before['setup']=check_setup()
            atomic_json(folder/'before.json',before)
            shutil.copyfile(__file__,folder/'runner-copy.py')
            shutil.copyfile('configs/benchmark-c19.toml',folder/'benchmark-c19.toml')
            return run_locked(cfg,meta,folder,kernel,start,True)
        finally:kernel.close()

if __name__=='__main__':
    os.umask(0o077)
    signal.signal(signal.SIGTERM,signal.default_int_handler)
    p=argparse.ArgumentParser(description=__doc__,allow_abbrev=False)
    m=p.add_mutually_exclusive_group(required=True)
    m.add_argument('--run',action='store_true')
    m.add_argument('--self-test',action='store_true')
    m.add_argument('--recover',type=Path)
    p.add_argument('--cap-272',action='store_true',help='If 303 W, apply the 272 W limit until reboot')

    p.add_argument('--supervised',action='store_true',help=argparse.SUPPRESS)
    args=p.parse_args()
    try:
        if not __debug__:raise RuntimeError('Do not use python -O')
        if args.self_test:selftest()
        else:sys.exit(main(args))
    except KeyboardInterrupt:sys.exit(130)
    except Exception as exc:sys.exit('Stopped: '+str(exc))
