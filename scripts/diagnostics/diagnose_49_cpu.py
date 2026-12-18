#!/usr/bin/env python3
"""One-hour Ubuntu isolation test. No GPU inference, power actions or permanent configuration edits."""
import argparse, datetime, hashlib, http.client, json, os, random, re, secrets, signal
import shutil, socket, subprocess, sys, tarfile, threading, time, tempfile, queue
from pathlib import Path
from collections import deque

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
def strict_object(pairs):
    result = {}
    for key,value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON key")
        result[key] = value
    return result


def nuance(v):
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
        text+="".join(f"M{8*n+i:05d} | Ana: "+rng.choice(BACKGROUND)+"\n" for i in range(8))+line+"\n"
    return text,gold

def logic(v):
    rng=random.Random(SEED+v)
    text="""Trace this Python 3 function for each independent input. Do not execute code or use tools.
Return just a flat JSON object, keys T01 through T10, with the integer return values. No prose.
def trace(xs, limit):
    pending = []
    total = 0
    for i, x in enumerate(xs):
        if x < 0:
            if pending:
                total -= pending.pop()
            continue
        if x % 3 == 0:
            pending.append(x + i)
        elif len(pending) >= limit:
            total += pending.pop(0) - x
        else:
            total += x * (i % 3)
        if total > 12:
            total = total // 2
    return total + sum(pending)
"""
    gold={}
    for i in range(10):
        key=f"T{i+1:02d}"
        xs=[rng.choice([-1,0,1,2,3,4,6,9,10]) for _ in range(8)]
        limit=rng.randint(1,3)
        text+=f"{key} = trace({xs}, {limit})\n"
        pending=[]; total=0
        for n,x in enumerate(xs):
            if x<0:
                if pending: total-=pending.pop()
                continue
            if x%3==0: pending.append(x+n)
            elif len(pending)>=limit: total+=pending.pop(0)-x
            else: total+=x*(n%3)
            if total>12: total//=2
        gold[key]=total+sum(pending)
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

# 0-8 min desktop idle, 8-14 min RAM integrity, 14-54 min CPU control, then observe recovery.
MODEL="qwen3.8:27b"
C48_SHA="ecaffcb24f552eb68a0a345036303bb0497f4a8347c954601ab8fdab03903e0c"
UNIT="ollabench-isolate49.service"
JOURNAL="/usr/bin/journalctl"
FAULT=re.compile(r"device lost from bus|SMU is in hanged state|SMU: bus error|MES failed to respond|failed to reg_write_reg_wait|failed to quiesce KFD|dpcd_set_link_settings.*failed|amdgpu.*(?:GPU reset (?:begin|failed|succe)|ring .*timeout|GPU fault|page fault|VM_L2_PROTECTION_FAULT|failed to export SMU)|PCIe Bus Error|AER:.*(?:Uncorrected|Fatal)|Hardware Error\]|machine check exception|[Oo]ut of memory:|oom-kill:|thermal shutdown|critical temperature reached|soft lockup|hard LOCKUP|kernel panic",re.I)
PCI=Path("/sys/bus/pci/devices/0000:03:00.0")
MIB=1024**2
def clock(): return time.monotonic()
def stamp(): return datetime.datetime.now().astimezone().isoformat(timespec="seconds")
def read(p):
    try:return Path(p).read_text().strip()
    except OSError:return None
def call(argv,timeout=10):
    r=subprocess.run(argv,capture_output=True,text=True,errors="replace",timeout=timeout)
    if r.returncode: raise RuntimeError(f"{argv[0]} {r.returncode}: {r.stderr[-300:]}")
    return r.stdout
def optional(argv):
    try:return call(argv)
    except Exception as e:return str(e)
def api(port,route,body=None,timeout=4):
    conn=http.client.HTTPConnection("127.0.0.1",port,timeout=timeout)
    try:
        conn.request("GET" if body is None else "POST","/api/"+route,
                     None if body is None else json.dumps(body),{"Content-Type":"application/json"})
        r=conn.getresponse();data=r.read()
        if r.status!=200:raise RuntimeError(f"{route} HTTP {r.status} {data[:300]!r}")
        result=json.loads(data)
        if "error" in result: raise RuntimeError(str(result["error"])[:300])
        return result
    finally:conn.close()

def cases():
    for v in range(4800,4850):
        for kind,mode,limit in [("nuance",False,768),("logic",False,512),
                                ("logic","low",3072),("nuance","low",4096),
                                ("nuance","medium",4096),("logic","medium",4096)]:
            text,gold=(nuance if kind=="nuance" else logic)(v)
            yield dict(task=kind,variant=v,think=mode,limit=limit,prompt=text,gold=gold,
                       sha256=hashlib.sha256(text.encode()).hexdigest())

def grade(c,r):
    n=r.get("prompt_eval_count");m=r.get("eval_count")
    if not r.get("done") or r.get("done_reason") not in ("stop","length") or type(n)!=int or type(m)!=int or not 0<m<=c["limit"] or not 0<n<=16384-c["limit"]:
        raise RuntimeError("Missing or invalid response counters or stop reason")
    if c["task"]=="nuance" and n<5000: raise RuntimeError("Unexpectedly short input")
    msg=r.get("message",{});ans=msg.get("content","")
    try: obj=json.loads(ans,object_pairs_hook=strict_object)
    except (ValueError,TypeError): obj=None
    obj=obj if isinstance(obj,dict) else {}
    wrong=[k for k,v in c["gold"].items() if type(obj.get(k))!=type(v) or obj.get(k)!=v]
    trace=len(msg.get("thinking") or "")
    return dict(correct=len(c["gold"])-len(wrong),total=len(c["gold"]),wrong=wrong,
                passed=not wrong and set(obj)==set(c["gold"]) and r["done_reason"]=="stop" and bool(trace)==bool(c["think"]),
                done_reason=r["done_reason"],prompt_tokens=n,generated=m,thinking_chars=trace,
                final=ans[:18000],tps=round(m*1e9/r["eval_duration"],3) if r.get("eval_duration") else None)
def archive(folder):
    dst=folder.with_suffix(".tar.gz");tmp=folder.with_suffix(".partial")
    with tarfile.open(tmp,"w:gz",compresslevel=2) as t:
        for x in folder.iterdir():
            if x.is_file() and x.suffix in (".json",".jsonl",".txt"): t.add(x,arcname=folder.name+"/"+x.name)
    with tmp.open("rb") as f:os.fsync(f.fileno())
    with tarfile.open(tmp) as t:
        if not any(n.endswith("/status.json") for n in t.getnames()):raise RuntimeError("Invalid archive")
    os.replace(tmp,dst);fsync_dir(folder.parent)
    return dst

def cpu_sensor():
    for h in Path("/sys/class/hwmon").glob("hwmon*"):
        if read(h/"name")=="k10temp":
            for label in h.glob("temp*_label"):
                if read(label)=="Tctl":return label.with_name(label.name.replace("label","input"))
    raise RuntimeError("No Ryzen Tctl sensor found")

def snapshot(sensor):
    mem={k:int(v) for k,v in re.findall(r"^(\w+):\s+(\d+)",Path("/proc/meminfo").read_text(),re.M)}
    return dict(time=stamp(),cpu_c=int(sensor.read_text())/1000,available_mib=mem["MemAvailable"]//1024,
                swap_used_mib=(mem["SwapTotal"]-mem["SwapFree"])//1024,load1=os.getloadavg()[0],
                gpu_present=PCI.exists(),runtime=read(PCI/"power/runtime_status"))
def inventory():
    out={"kernel":os.uname().release,"boot":read("/proc/sys/kernel/random/boot_id")}
    for label in ("board_name","bios_version","bios_date"):
        out[label]=read("/sys/class/dmi/id/"+label)
    for name in ("current_link_width","current_link_speed","max_link_width","max_link_speed","power/control","power/runtime_status","vendor","device"):
        out[name]=read(PCI/name)
    out["aer"]={str(f):read(f) for node in (PCI.resolve(),*PCI.resolve().parents) for f in node.glob("aer_*") if f.is_file()}
    out["firmware"]=optional(["dpkg-query","-W","linux-firmware"])
    out["monitors"]={p.parent.name:read(p) for p in Path("/sys/class/drm").glob("card*-*/status")}
    return out

# Only this fixed command runs under the system Ollama account. Child gets a private /dev.
# The controlling process keeps stdin open. EOF terminates the private daemon.
WRAPPER=r"""
set -eu
test ! -e /dev/kfd && test ! -e /dev/dri || exit 81
test -d /usr/share/ollama/.ollama/models/blobs || exit 82
echo CPU_SANDBOX_OK
/usr/local/bin/ollama serve </dev/null &
pid=$!
trap 'kill -TERM "$pid" 2>/dev/null || true' EXIT
while kill -0 "$pid" 2>/dev/null; do
    if IFS= read -r -t 2 line; then break; else rc=$?; if [ "$rc" -le 128 ]; then break; fi; fi
done
"""
def service_args(port):
    return ["sudo","-n","/usr/bin/systemd-run","--unit="+UNIT,"--service-type=exec","--collect",
        "--wait","--pipe","--expand-environment=no","--uid=ollama","--gid=ollama",
        "-p","PrivateDevices=yes","-p","NoNewPrivileges=yes","-p","PrivateTmp=yes",
        "-p","RuntimeMaxSec=58min","-p","TimeoutStopSec=15s","-p","MemoryMax=23G",
        "-p","CPUQuota=400%","-p","Nice=10","-p","ReadOnlyPaths=/usr/share/ollama/.ollama/models",
        "-p","IPAddressDeny=any","-p","IPAddressAllow=localhost",
        "--setenv=HOME=/usr/share/ollama","--setenv=OLLAMA_HOST=127.0.0.1:"+str(port),
        "--setenv=OLLAMA_MODELS=/usr/share/ollama/.ollama/models","--setenv=OLLAMA_NO_CLOUD=1",
        "--setenv=OLLAMA_NOPRUNE=1","--setenv=OLLAMA_NUM_PARALLEL=1","--setenv=OLLAMA_MAX_LOADED_MODELS=1",
        "--setenv=OLLAMA_KV_CACHE_TYPE=q4_0","--setenv=OLLAMA_CONTEXT_LENGTH=16384",
        "/usr/bin/bash","-c",WRAPPER]

class Run:
    def __init__(self):
        diagnostics = Path.cwd() / "diagnostics"
        diagnostics.mkdir(mode=0o700, exist_ok=True)
        self.dir=Path(tempfile.mkdtemp(prefix="isolation49-"+datetime.datetime.now().strftime("%Y%m%d-%H%M%S")+"-",dir=diagnostics))
        self.start=clock();self.lastsave=-1e6;self.lastsample=-1e6;self.lastapi=-1e6
        self.proc=None;self.j=None;self.events=queue.Queue();self.port=None
        self.status=dict(start=stamp(),stage="preflight",state="running",completed=0,primary_error=None,secondary=[],stages=[])
        self.records=[];self.tail=deque(maxlen=32);self.loaded=False
    def save(self):
        atomic_json(self.dir/"status.json",dict(self.status,elapsed_s=round(clock()-self.start,1)))
        atomic_json(self.dir/"scores.json",self.records)
        archive(self.dir);self.lastsave=clock()
    def stage(self,title):
        print(stamp(),title,flush=True)
        self.status.update(stage=title)
        self.status["stages"].append([title,stamp()]);self.save()
    def log(self,name,data):
        with (self.dir/name).open("a") as f:
            f.write(json.dumps(data,ensure_ascii=False)+"\n");f.flush();os.fsync(f.fileno())
    def start_monitor(self):
        self.sensor=cpu_sensor()
        self.j=subprocess.Popen(["/usr/bin/journalctl","-k","-b","-q","-o","short-monotonic","-f","-n","0","--no-pager"],
                                stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,text=True,errors="replace")
        def watch():
            for line in self.j.stdout:
                if FAULT.search(line):self.events.put(line.strip())
        self.watcher=threading.Thread(target=watch,daemon=True);self.watcher.start()
        boot=call([JOURNAL,"-k","-b","-q","-o","short-monotonic","--no-pager"],30)
        if not boot.strip():raise RuntimeError("No kernel journal access")
        lines=[l for l in boot.splitlines() if re.search(r"amdgpu|AER:|MCE:|EDAC|hardware error|uncleanly",l,re.I)]
        (self.dir/"boot-gpu.txt").write_text("\n".join(lines[-250:]))
        fault=next((l for l in boot.splitlines() if FAULT.search(l)),None)
        if fault:raise RuntimeError("Fault already present on this boot: "+fault)
        self.tick()
        if api(11434,"ps")["models"]:raise RuntimeError("An existing Ollama model is loaded. Close other clients first.")
        sysinfo=inventory()
        if Path("/usr/sbin/dmidecode").exists():
            dmi=optional(["sudo","-n","/usr/sbin/dmidecode","--type","17"])
            sysinfo["memory"]=re.findall(r"^\s*((?:Configured Memory Speed|Speed|Part Number|Size):[^\n]+)",dmi,re.M)
        atomic_json(self.dir/"before.json",sysinfo)
    def tick(self):
        if not self.events.empty():
            line=self.events.get();self.log("alerts.jsonl",dict(time=stamp(),message=line));raise RuntimeError(line)
        if self.j.poll() is not None or not self.watcher.is_alive():raise RuntimeError("Kernel monitor lost")
        now=clock()
        if now-self.lastsample>=2:
            s=snapshot(self.sensor);self.log("telemetry.jsonl",s);self.lastsample=now
            if s["cpu_c"]>=85 or s["available_mib"]<4096 or s["swap_used_mib"]>self.swap0+256 or not s["gpu_present"]:
                raise RuntimeError("Resource guard: "+str(s))
        if now-self.lastsave>=30:self.save()
        if self.proc and self.proc.poll() is not None:raise RuntimeError("Private server exited. See server-tail.txt")
        if now-self.lastapi>=5:
            self.lastapi=now
            if api(11434,"ps",timeout=2)["models"]:raise RuntimeError("Other model loaded on ordinary Ollama")
    def idle(self,until):
        while clock()<until:
            self.tick();time.sleep(min(.5,max(0,until-clock())))
    def ram_check(self,until):
        blocks=[]
        for _ in range(16):
            self.tick();b=os.urandom(16*MIB);blocks.append((b,hashlib.sha256(b).digest()))
        count=0
        while clock()<until:
            for b,d in blocks:
                self.tick()
                if hashlib.sha256(b).digest()!=d:raise RuntimeError("RAM checksum mismatch")
            count+=1;self.status["ram_passes"]=count
            self.idle(min(until,clock()+15))
    def server(self):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1",0)); self.port=sock.getsockname()[1]
        self.proc=subprocess.Popen(service_args(self.port),stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,
                                   text=True,errors="replace")
        ok=threading.Event()
        def drain():
            for line in self.proc.stdout:
                if line.strip()=="CPU_SANDBOX_OK":ok.set()
                if re.search(r"failed|error|offload|CPU_SANDBOX|denied|timed out|not found|permission|password|unit |listening on",line,re.I):
                    self.tail.append(line.strip()[:500])
        threading.Thread(target=drain,daemon=True).start()
        end=clock()+35
        while clock()<end:
            self.tick()
            if ok.is_set():
                try: ver=api(self.port,"version",timeout=2)["version"]
                except (OSError,http.client.HTTPException):
                    time.sleep(.5);continue
                tags=api(self.port,"tags")["models"]
                if not any(x.get("name")==MODEL and x.get("digest")==MODEL_DIGEST for x in tags):
                    raise RuntimeError("Expected installed Qwen digest missing. No model will be downloaded.")
                self.status.update(private_devices_verified=True,ollama=ver)
                return
            time.sleep(.25)
        raise RuntimeError("Private CPU server not ready")
    def verify_cpu(self,required):
        models=api(self.port,"ps",timeout=4)["models"]
        if not models and not required:return
        if len(models)!=1 or models[0].get("size_vram")!=0 or models[0].get("name")!=MODEL:
            raise RuntimeError("CPU-only placement not confirmed")
        self.status["placement_cpu_confirmed"]=True
    def infer(self,case,until):
        self.status["active"]={k:v for k,v in case.items() if k not in ("prompt","gold")}
        self.save()
        payload=dict(model=MODEL,stream=False,format="json",think=case["think"],keep_alive="10m",
                     messages=[dict(role="user",content=case["prompt"])],
                     options=dict(num_gpu=0,num_thread=4,num_ctx=16384,num_predict=case["limit"],seed=SEED,temperature=0))
        result=queue.Queue();start=clock()
        def post():
            try:result.put(api(self.port,"chat",payload,timeout=1500))
            except Exception as exc:result.put(exc)
        threading.Thread(target=post,daemon=True).start()
        nextcheck=start+10
        while result.empty():
            self.tick()
            if clock()>=until:
                self.status["time_limited_request"]=self.status.pop("active");self.save()
                return False
            if clock()-start>=1400:raise RuntimeError("CPU request exceeded 1400 seconds")
            if clock()>=nextcheck:
                self.verify_cpu(False);nextcheck=clock()+15
            time.sleep(.4)
        r=result.get()
        if isinstance(r,Exception):raise r
        self.verify_cpu(True)
        score=grade(case,r);score.update(self.status.pop("active"),seconds=round(clock()-start,2))
        self.records.append(score);self.status["completed"]=len(self.records);self.save()
        print(stamp(),case["task"],case["think"],score["correct"],"/",score["total"],score["done_reason"],flush=True)
        return True
    def stop_server(self):
        p=self.proc
        if not p:return
        try:
            if p.poll() is None:
                try:p.stdin.close()
                except BrokenPipeError:pass
                p.wait(timeout=23)
            active=optional(["/usr/bin/systemctl","show",UNIT,"-p","ActiveState","--value"]).strip()
            if active not in ("inactive","failed"):
                raise RuntimeError("Private unit still running. Check sudo systemctl stop "+UNIT)
        finally:
            self.proc=None
            (self.dir/"server-tail.txt").write_text("\n".join(list(self.tail)))
    def execute(self):
        print("Checkpoints:",self.dir,flush=True)
        try:
            self.save()
            self.swap0=snapshot(cpu_sensor())["swap_used_mib"]
            self.start_monitor()
            self.status["boot_checked"]=True
            self.stage("Starting isolated service without loading a model")
            self.server()
            self.stage("1. Desktop idle and kernel monitoring")
            self.idle(self.start+480)
            self.stage("2. Repeated 256 MiB RAM checksum")
            self.ram_check(self.start+840)
            self.stage("3. Private CPU-only Qwen control")
            if snapshot(self.sensor)["available_mib"]<23552: raise RuntimeError("Less than 23 GiB available for CPU control")
            until=self.start+3240
            for case in cases():
                if until-clock() < (120 if case["think"] is False else 300):break
                if not self.infer(case,until):break
                self.idle(min(clock()+25,until))
            self.stop_server()
            self.stage("4. Post-unload and idle observation")
            self.idle(self.start+3590)
            self.tick()
            atomic_json(self.dir/"after.json",inventory())
            if not self.records:raise RuntimeError("No complete CPU controls recorded")
            self.status["state"]="completed"
        except BaseException as exc:
            self.status.update(state="stopped",primary_error=str(exc) or type(exc).__name__)
            print("Stopped:",self.status["primary_error"],flush=True)
            try:self.save()
            except Exception as e:self.status["secondary"].append(str(e))
        finally:
            try:self.stop_server()
            except Exception as e:self.status["secondary"].append(str(e))
            if self.j and self.j.poll() is None:self.j.terminate()
            self.status["finished"]=stamp()
            self.save()
            print("Send:",self.dir.with_suffix(".tar.gz"),flush=True)
        return int(self.status["state"]!="completed" or bool(self.status["secondary"]))

def self_test():
    c=next(cases())
    assert c["sha256"]==C48_SHA
    assert FAULT.search("amdgpu 0000:03:00.0: device lost from bus!")
    assert FAULT.search("amdgpu 0000:03:00.0: MES failed to respond to msg=MISC (WAIT_REG_MEM)")
    r=dict(done=True,done_reason="stop",prompt_eval_count=6168,eval_count=204,message={"content":json.dumps(c["gold"])})
    assert grade(c,r)["passed"] and not grade(c,dict(r,done_reason="length"))["passed"]
    assert "PrivateDevices=yes" in service_args(13400)
    subprocess.run(["bash","-n","-c",WRAPPER],check=True)
    print("Offline tests passed",flush=True)

if __name__=="__main__":
    os.umask(0o077)
    p=argparse.ArgumentParser(description=__doc__)
    m=p.add_mutually_exclusive_group(required=True)
    m.add_argument("--self-test",action="store_true");m.add_argument("--run",action="store_true")
    args=p.parse_args()
    if not __debug__:sys.exit("Run without -O")
    self_test()
    if args.run:
        if os.geteuid()==0:sys.exit("Use normal account, not sudo python")
        if Path("/run/systemd/shutdown/scheduled").exists():sys.exit("A system power action is pending")
        if not Path("results/bench.sqlite").is_file():sys.exit("Run from ~/Projects/BenchmarkQwen3827B")
        if shutil.disk_usage(".").free<512*MIB:sys.exit("Free 512 MiB first")
        signal.signal(signal.SIGTERM,signal.default_int_handler)
        subprocess.run(["sudo","-v"],check=True)
        subprocess.run(["sudo","-n","/usr/bin/test","-d","/usr/share/ollama/.ollama/models/blobs"],check=True)
        sys.exit(Run().execute())
