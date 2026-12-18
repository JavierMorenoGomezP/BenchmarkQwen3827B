#!/usr/bin/env python3
"""Two-hour local quality suite. No power actions. Run from the Ubuntu Ollabench project."""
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
    "OLLAMA_CONTEXT_LENGTH": "16384", "OLLAMA_KV_CACHE_TYPE": "q4_0",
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



# The first set in each stage is prioritized. Extra variants run until the time limit.
GROUPS=[("reasoning",34),("kv-q4-control",54),("whole-vs-split",85),("pipeline",118)]
WORK_MINUTES=118
COOL_MIN=35
COOL_MAX=180
COOL_LIMITS={"gpu_edge_c":50,"gpu_junction_c":60,"gpu_mem_c":65}
MODES=[False,"low","medium","xhigh"]
FIELDS=["a_inicial","b_inicial","a_final","b_final"]
OLD_BOOT="d04ff492f9db42288451361d6303ea95"

def build_cases(group):
    cases=[]
    def add(task,v,mode,ctx,goal,out):
        cases.append(dict(phase="B",context=ctx,occupancy=round(100*goal/ctx),target=goal,
            input_goal=goal,output=out,think=mode,variant=v,kind="single",minutes=0,
            gpu_layers=None,task=task))
    for cycle in range(24):
        v=4800+cycle
        if group=="reasoning":
            for task in ("nuance","logic"):
                for mode in MODES[cycle%4:]+MODES[:cycle%4]:
                    add(task,v,mode,32768,8000 if task=="nuance" else 1400,
                        {False:3072,"low":8192,"medium":12288,"xhigh":20480}[mode])
        elif group=="kv-q4-control":
            for goal in (20000,8000,16000):
                add("control",4900+cycle,"medium",32768,goal,10240)
        elif group=="whole-vs-split":
            goal=[32000,40000,24000][cycle%3]
            for part in ("whole","first","last"):
                add(part,5000+cycle,"medium",65536 if part=="whole" else (49152 if goal==40000 else 32768),
                    goal if part=="whole" else goal//2,12288)
        elif group=="pipeline":
            for task,mode,ctx,goal,out in [("filter",False,16384,7000,4096),
                    ("extract","medium",32768,4000,12288),("report","medium",32768,3000,12288)]:
                add(task,5100+cycle,mode,ctx,goal,out)
    return cases

def full_plan():
    return [build_cases(g) for g,_ in GROUPS]

def request_limit(c):
    return math.ceil(45+c["output"]/44+c["input_goal"]/430)

def previous(records,v,task):
    for r in reversed(records):
        if r["case"]["variant"]==v and r["case"]["task"]==task:
            if r["outcome"]=="complete" and isinstance(r.get("parsed"),dict):
                return r["parsed"]
            break
    return {}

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

def derive(data):
    out={}
    for key in TOPICS:
        def stance(f):
            a=data.get(key+"."+f)
            if isinstance(a,str) and re.fullmatch(r"(si|no)@M\d{5}",a): return a.split("@")[0]
        ai,bi,af,bf=[stance(f) for f in FIELDS]
        for label,p,q in [("agreement",af,bf),("change_a",ai,af),("change_b",bi,bf)]:
            out[key+"."+label]=None if p is None or q is None else ((p==q) if label=="agreement" else (p!=q))
    return out

def task_data(case,records):
    task=case["task"]; v=case["variant"]; goal=case["input_goal"]
    extra={}
    if task=="nuance": text,gold=nuance(v)
    elif task=="logic": text,gold=logic(v)
    else:
        if task in ("first","last"): goal*=2
        if task in ("filter","extract","report"): goal=7000
        lines,topics=chat(goal,v)
        by_id={s[:6]:s for s in lines}
        ev=evidence_map(topics)
        all_fields=flat(topics,ev)
        if task in ("whole","first","last","control"):
            fields=FIELDS
            if task in ("first","last"):
                ordered=sorted(ev)
                cut=(int(ordered[15][1:])+int(ordered[16][1:]))//2
                lines=lines[:cut] if task=="first" else lines[cut:]
                fields=FIELDS[:2] if task=="first" else FIELDS[2:]
            text=extract_prompt(lines,fields)
            gold=flat(topics,{s[:6] for s in lines})
            if task=="last": extra["whole_gold"]=all_fields
        elif task=="filter":
            text=("Selecciona todos los mensajes que expresen una postura moral PROPIA de Ana o Luis sobre las preguntas. "
                  "No incluyas menciones neutrales. Devuelve solo un objeto JSON con una clave ids, "
                  "una lista de IDs Mxxxxx sin duplicados.\n"+QUESTIONS+"\n"+"\n".join(lines))
            gold={"ids":sorted(ev)}
        elif task=="extract":
            ids=previous(records,v,"filter").get("ids")
            ids=set(x for x in ids if isinstance(x,str)) if isinstance(ids,list) else set()
            selected=[s for s in lines if s[:6] in ids]
            if not selected: raise MissingInput("No usable IDs from filter")
            text=extract_prompt(selected,FIELDS);gold=all_fields
            extra["kept_ids"]=[s[:6] for s in selected]
        elif task=="report":
            ext=previous(records,v,"extract")
            # Verify selected IDs and speakers without consulting the answer key.
            used=previous(records,v,"filter").get("ids",[])
            clean={}
            for key in TOPICS:
                for f in FIELDS:
                    k=key+"."+f; a=ext.get(k)
                    if isinstance(a,str) and re.fullmatch(r"(si|no)@M\d{5}",a):
                        ident=a.split("@")[1]
                        who="Ana" if f.startswith("a") else "Luis"
                        if ident in used and by_id.get(ident,"").startswith(ident+" | "+who+":"):
                            clean[k]=a
            if not clean: raise MissingInput("No valid upstream evidence for report")
            evidence=sorted({a.split("@")[1] for a in clean.values()})
            extra.update(sanitized=clean,derived=derive(clean),allowed_ids=evidence)
            text=("Write a short report in English using only the supplied evidence. Respond with one JSON object. "
                  "Use keys ana, luis, agreements, disagreements, each a nonempty English paragraph with at least one source ID "
                  "like M00123 and at most 150 words. Mention uncertainty and avoid guessing. Add a fifth key flags, "
                  "a JSON object containing all 24 provided flag keys and their boolean or null values. "
                  "Use the Spanish propositions below. a=Ana, b=Luis.\n"+QUESTIONS+
                  "\nExtracted: "+json.dumps(clean)+"\nFlags: "+json.dumps(extra["derived"])+
                  "\nSources:\n"+"\n".join(by_id[i] for i in evidence))
            gold={"flags":derive(all_fields)}
        else: raise ValueError(task)
    est=estimate(text)
    if estimate(text)+case["output"]+512>case["context"]:
        raise RuntimeError("Insufficient input reserve")
    return text,dict(gold=gold,extra=extra),dict(estimated_input=est,
              prompt_sha256=hashlib.sha256(text.encode()).hexdigest())

class MissingInput(Exception): pass

def score_case(case,answer,expected,records):
    task=case["task"]; gold=expected["gold"]; extra=expected["extra"]
    try: obj=json.loads(answer,object_pairs_hook=strict_object)
    except (TypeError,ValueError,RecursionError): obj=None
    valid=isinstance(obj,dict)
    if not valid: obj={}
    details={}; format_ok=valid
    if task=="filter":
        got=obj.get("ids")
        ids=[i for i in got if isinstance(i,str)] if isinstance(got,list) else []
        want=set(gold["ids"]); found=set(ids)
        n=len(want); correct=len(want&found)
        format_ok=valid and set(obj)=={"ids"} and isinstance(got,list) and len(got)==len(found) and not found-want
        details.update(missing=sorted(want-found),extra_ids=sorted(found-want),recall=correct/n,
                       precision=correct/max(1,len(found)))
    else:
        a=obj
        if task=="report":
            a=obj.get("flags")
            if not isinstance(a,dict): a={}
            gold=gold["flags"]
            sections=("ana","luis","agreements","disagreements")
            format_ok=valid and set(obj)==set(sections)|{"flags"}
            for section in sections:
                prose=obj.get(section)
                if not isinstance(prose,str): prose=""
                cited=set(re.findall(r"\bM\d{5}\b",prose))
                if not cited or not cited<=set(extra["allowed_ids"]) or not 1<=len(prose.split())<=150:
                    format_ok=False
            details["manual_prose_review_required"]=True
        format_ok=format_ok and set(a)==set(gold)
        errors=[k for k,x in gold.items() if type(a.get(k))!=type(x) or a.get(k)!=x]
        n=len(gold);correct=n-len(errors)
        details["wrong_keys"]=errors
        if task=="last":
            prev=previous(records,case["variant"],"first")
            merged={k:x for k,x in prev.items() if k.endswith("_inicial")}
            merged.update({k:x for k,x in a.items() if k.endswith("_final")})
            whole=previous(records,case["variant"],"whole")
            target=extra["whole_gold"]
            details["both_halves_available"]=bool(prev and a)
            for label,data in (("whole",whole),("merged",merged)):
                details[label+"_correct_of_32"]=sum(data.get(k)==x for k,x in target.items())
                details[label+"_flags_of_24"]=sum(derive(data)[k]==x for k,x in derive(target).items())
    return dict(parsed=obj,valid_object=valid,format_ok=bool(format_ok),correct_fields=correct,
                total_fields=n,accuracy=correct/n,perfect=bool(format_ok and correct==n),**details)

def self_test():
    if not __debug__: raise RuntimeError("Use standard Python without -O")
    for (name,_),cases in zip(GROUPS,full_plan()):
        records=[];seen={}
        for case in cases[:{"reasoning":8,"kv-q4-control":3,"whole-vs-split":3,"pipeline":3}[name]]:
            text,e,info=task_data(case,records)
            task=case["task"]
            if task in seen and name=="reasoning": assert seen[task]==text
            seen[task]=text
            gold=e["gold"].copy()
            if task=="report":
                for k in ("ana","luis","agreements","disagreements"): gold[k]="Evidence "+e["extra"]["allowed_ids"][0]
            r=score_case(case,json.dumps(gold),e,records)
            assert r["perfect"] and not score_case(case,"{}",e,records)["perfect"]
            if task=="last": assert r["merged_correct_of_32"]==r["whole_correct_of_32"]==32
            r.update(case=case,outcome="complete");records.append(r)
        print(name,"offline checks passed")
    assert GROUPS[-1][1]==WORK_MINUTES
    assert max(c["context"] for g in full_plan() for c in g)==65536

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
    if set(c["context"] for g in full_plan() for c in g)-set(cfg.contexts):
        raise RuntimeError("Required context not configured")
    return cfg

def journal_access():
    # Confirm actual records, rather than considering an empty successful invocation proof.
    for args in (["-k"],["-u","ollama.service"]):
        out=subprocess.run(["journalctl",*args,"-b","-n","1","-o","json","--no-pager","-q"],
                           capture_output=True,text=True,timeout=10,check=True)
        if not out.stdout.strip():
            raise RuntimeError("Journal visibility not verified; refusing unattended inference")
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
    with lock():
        check_database()
    init=check_setup()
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

def cooldown(engine,minimum=COOL_MIN,until=None):
    """Monitor remains running while unloaded. No forced fan or power changes."""
    start=time.monotonic()
    last={}
    while True:
        engine.monitor.check()
        row=engine.monitor.latest()
        last=json.loads(row["data"])
        elapsed=time.monotonic()-start
        cool=all(isinstance(last.get(k),(float,int)) and last[k]<=v for k,v in COOL_LIMITS.items())
        if elapsed>=minimum and cool:
            break
        if until is not None and time.monotonic()>=until:
            break
        if elapsed>=COOL_MAX:
            # Warm starts allowed only below these deliberately tighter limits.
            if not all(isinstance(last.get(k),(float,int)) and last[k]<=v for k,v in
                       {"gpu_edge_c":60,"gpu_junction_c":75,"gpu_mem_c":78}.items()):
                raise RuntimeError("GPU not sufficiently cooled after three minutes")
            break
        time.sleep(2)
    return dict(seconds=round(time.monotonic()-start,1),
                reached_target=cool,temps={k:last.get(k) for k in COOL_LIMITS})

def group_run(db,base_cfg,name,number,deadline,suite):
    from ollabench import runner
    from ollabench.report import generate
    cases=build_cases(name)
    cfg=replace(base_cfg,request_seconds=max(request_limit(c) for c in cases))
    init=check_setup()
    journal_access()
    meta=runner.preflight(cfg)
    if meta["blocked"]: raise RuntimeError(" / ".join(meta["blocked"]))
    if meta["ollama"]["tag"].get("digest") != MODEL_DIGEST or "xhigh" not in meta["ollama"]["modes"]:
        raise RuntimeError("Model or capabilities changed")
    notes=["Local synthetic quality suite. See quality.json for per-task scoring.",
           "Reports are checked for structure, citations and flags. Prose needs human review.",
           "First vs last halves have known chronological boundaries. No arbitrary chunking assumed.",
           "Unstarted rows are normal when the time budget is reached. KV target q4_0."]
    cid=db.create("full",asdict(cfg),meta,cases,notes)
    folder=suite/f"{number:02d}-{name}-campaign-{cid}"
    folder.mkdir()
    archive=suite/f"{number:02d}-{name}-campaign-{cid}.tar.gz"
    report_dir=Path("results")/f"campaign-{cid}"
    print(f"Campaign {cid}, group {name}",flush=True)
    shutil.copy2(Path(__file__).resolve(),folder/"suite.py")
    shutil.copy2("configs/benchmark-c19.toml",folder/"benchmark-c19.toml")
    if number==1 and (suite/"display-events.json").exists(): shutil.copy2(suite/"display-events.json",folder/"display-events.json")
    atomic_json(folder/"initial-configuration.json",init)
    atomic_json(folder/"plan.json",cases)
    records=[]; corpora=[]; cooling=[]
    status=dict(campaign=cid,group=name,state="running",reason=None,completed_requests=0)
    original_task,original_evaluate=runner.task,runner.evaluate
    class QualityFailure(RuntimeError): pass
    def make_task(case,seed):
        return task_data(case,records)
    def evaluate(case,stats,expected):
        result=score_case(case,stats.get("answer",""),expected,records)
        result.update(case=case,raw_answer=stats.get("answer",""),
                      reasoning_chars=stats.get("reasoning_chars"),final_chars=stats.get("final_chars"),
                      measured_prompt_tokens=stats.get("prompt_eval_count"),
                      generated_tokens=stats.get("eval_count"),elapsed_s=stats.get("elapsed_s"),
                      first_reasoning_s=stats.get("first_reasoning_s"),first_final_s=stats.get("first_final_s"),
                      placement=stats.get("placement"),done_reason=stats.get("done_reason"),
                      outcome="unverified",integrity_verified=False,
                      actual_goal_ratio=(stats.get("prompt_eval_count") or 0)/case["input_goal"])
        records.append(result)
        atomic_json(folder/"quality.json",records)
        err=None
        try:
            original_evaluate(case,stats,{})
        except RuntimeError as exc:
            # No broad exceptions, no relaxation of native safety checks.
            if str(exc)!="budget exhausted during reasoning": raise
            err=str(exc)
        finally:
            stats["correct"]=False
            stats["score"]=min(4,int(5*result["accuracy"]))
            stats["analysis_quality"]=result
        outcome=completion_status(case,stats,err)
        result.update(outcome=outcome,integrity_verified=True,
                      thinking_trace_verified=bool(stats.get("reasoning_chars"))==(case["think"] is not False))
        result["perfect"]=bool(result["perfect"] and outcome=="complete" and result["thinking_trace_verified"])
        stats["correct"]=result["perfect"]
        stats["score"]=5 if result["perfect"] else min(4,int(5*result["accuracy"]))
        atomic_json(folder/"quality.json",records)
        if not result["perfect"]:
            raise QualityFailure("Verified terminal response: budget or quality mismatch")
    def checkpoint():
        atomic_json(folder/"status.json",status)
        atomic_json(folder/"cooldown.json",cooling)
        db_export(cid,folder/"database-rows.json")
        archive_group(folder,archive)
        print(f"Checkpoint: {archive}",flush=True)
    runner.task,runner.evaluate=make_task,evaluate
    engine=runner.Runner(cfg,db,cid,meta)
    db.state(cid,"running")
    failures=0
    try:
        checkpoint()
        engine.monitor.start()
        first=json.loads(engine.monitor.latest()["data"])
        if number>1 or not all(isinstance(first.get(k),(float,int)) and first[k]<=v for k,v in COOL_LIMITS.items()):
            status["initial_cooldown"]=cooldown(engine,40)
        for step,case in enumerate(cases):
            engine.monitor.check()
            # Start only if the full bounded request and unload have time to finish.
            # A new group still checks temperatures before its first inference.
            if time.monotonic()+request_limit(case)+50>deadline:
                status["time_limited"]=True
                break
            engine.release()
            engine.monitor.check()
            check_setup()
            if shutil.disk_usage(suite).free < 512*1024**2: raise RuntimeError("Low disk space")
            try:
                prompt,gold,info=task_data(case,records)
            except MissingInput as exc:
                status.setdefault("skipped",[]).append(dict(step=step,task=case["task"],reason=str(exc)))
                checkpoint()
                continue
            corpora.append(dict(case=case,prompt=prompt,expected=gold,**info))
            atomic_json(folder/"corpus.json",corpora)
            status["active_step"]=step
            before=json.loads(engine.monitor.latest()["data"])
            status.setdefault("starts",[]).append(dict(step=step,timeout_s=request_limit(case),
                    initial_temps={k:before.get(k) for k in COOL_LIMITS},input_goal=case["input_goal"],
                    context=case["context"],budget=case["output"],variant=case["variant"]))
            checkpoint()  # archive before the potentially long inference
            # Runner.stream and HTTP client use this longer bounded per-request timeout.
            req_cfg=replace(cfg,request_seconds=request_limit(case))
            engine.cfg=req_cfg
            engine.client.cfg=req_cfg
            print(f"Starting request {step+1} with {case['input_goal']} input goal at {case['context']} context",flush=True)
            try:
                engine.request(case,step,0)
            except QualityFailure:
                row=db.sql("SELECT state FROM requests WHERE campaign=? AND step=? AND seq=?",
                           (cid,step,0)).fetchone()
                if not row or row[0]!="failed": raise RuntimeError("Quality result not durably recorded")
                engine.monitor.check()
                failures+=1
                print("Verified terminal quality/budget failure; continuing.",flush=True)
            status["completed_requests"]+=1
            status["quality_failures"]=failures
            # First preserve completed response, THEN unload; even a release failure
            # must leave its preceding response available.
            checkpoint()
            engine.release()
            engine.monitor.check()
            if time.monotonic()+COOL_MIN+25<deadline:
                cooling.append(dict(step=step,**cooldown(engine,until=deadline-15)))
            status["active_step"]=None
            checkpoint()
        engine.release()
        engine.monitor.check()
        status.update(state="completed",reason=f"{failures} verified quality/budget failures")
        if not status["completed_requests"]: status["reason"]="No time remaining"
    except BaseException as exc:
        status.update(state="failed",reason=str(exc) or type(exc).__name__)
        # Preserve evidence before attempting cleanup.
        try: checkpoint()
        except Exception as export: print("Emergency checkpoint failed:",export,flush=True)
        try: engine.release()
        except BaseException as cleanup:
            status["cleanup_error"]=str(cleanup)
    finally:
        try: engine.monitor.close()
        finally:
            runner.task,runner.evaluate=original_task,original_evaluate
            db.state(cid,status["state"],status["reason"])
    try: atomic_json(folder/"final-configuration.json",check_setup())
    except Exception as exc:
        status["state"]="failed"; status["reason"]="Final configuration check: "+str(exc)
        db.state(cid,"failed",status["reason"])
    try:
        (folder/"final-ollama-ps.txt").write_text(cmd("ollama","ps")+"\n")
    except Exception as exc:
        status["state"]="failed"; status["reason"]="Final Ollama state unverified: "+str(exc)
        db.state(cid,"failed",status["reason"])
    try: generate(db,cid,"results")
    except Exception as exc:
        (folder/"report-error.txt").write_text(str(exc))
    checkpoint()
    archive_group(folder,archive,report_dir)
    print(f"Group {name}: {status['state']}; {status['reason']}",flush=True)
    return status

def worker(suite):
    if os.geteuid()==0:
        raise RuntimeError("Inference worker must not run as root")
    suite=suite.resolve()
    start=time.monotonic()
    overview=dict(state="starting",groups=[],start=datetime.datetime.now().astimezone().isoformat(),
                  stage_deadlines_min=GROUPS,work_minutes=WORK_MINUTES)
    atomic_json(suite/"suite-status.json",overview)
    try:
        diagnostic(suite)
        cfg,init,meta=precheck()
        from ollabench import runner
        from ollabench.store import Store,lock
        overview["state"]="running"
        atomic_json(suite/"suite-status.json",overview)
        with lock():
            db=Store("results/bench.sqlite")
            runner.recover(db)
            for i,(name,minutes) in enumerate(GROUPS,1):
                deadline=start+minutes*60
                result=group_run(db,cfg,name,i,deadline,suite)
                overview["groups"].append(result)
                atomic_json(suite/"suite-status.json",overview)
                if result["state"]!="completed":
                    raise RuntimeError(f"Hard stop in {name}: {result['reason']}")
            overview["state"]="completed"
    except BaseException as exc:
        overview.update(state="failed",reason=str(exc) or type(exc).__name__)
        print("Suite stopped:",overview["reason"],flush=True)
    finally:
        overview["elapsed_minutes"]=round((time.monotonic()-start)/60,2)
        atomic_json(suite/"suite-status.json",overview)
        # All archives are already valid at this point. Attach overview to the last
        # group's directory and re-export; if interrupted, previous archive survives.
        dirs=sorted(p for p in suite.iterdir() if p.is_dir())
        if dirs and (dirs[-1]/"status.json").exists():
            last=dirs[-1]
            atomic_json(last/"suite-status.json",overview)
            stat=json.loads((last/"status.json").read_text())
            archive_group(last,suite/(last.name+".tar.gz"),Path("results")/f"campaign-{stat['campaign']}")
        print(f"Results: {suite}. Suite finished. No power action.",flush=True)
        os.sync()
    return int(overview["state"]!="completed")

def recover(suite):
    # After an unexpected reboot, regenerate group archive(s) including the last
    # committed in-progress rows. No inference and no service changes.
    if not suite.name.startswith("quality-suite-") or suite.parent != SUITES_DIR:
        raise RuntimeError("Select a directory under results/suites from the project root")
    if subprocess.run(["systemctl","--user","is-active","--quiet","ollabench-quality.service"]).returncode==0:
        raise RuntimeError("The benchmark is still running")
    for folder in sorted(p for p in suite.iterdir() if p.is_dir() and (p/"status.json").is_file()):
        status=json.loads((folder/"status.json").read_text())
        cid=status["campaign"]
        db_export(cid,folder/"database-rows-recovered.json")
        archive_group(folder,suite/(folder.name+".tar.gz"),Path("results")/f"campaign-{cid}")
        print("Recovered",folder.name)

def diagnostic(suite):
    diagnostics={}
    for boot in [OLD_BOOT,"0"]:
        args=["journalctl","-q","--no-pager","-k","-b",boot,"-o","short-iso",
              "--grep","(?i)(dpcd_set_link_settings|device lost from bus|GPU reset (begin|fail|succe)|SMU is in hanged state|MES failed|ring .*timeout|pcie bus error|GPU fault|out of memory)","-n","80"]
        try:
            r=subprocess.run(args,capture_output=True,text=True,timeout=15)
            diagnostics[boot]=dict(code=r.returncode,output=r.stdout,errors=r.stderr)
        except Exception as exc: diagnostics[boot]=dict(error=str(exc))
    atomic_json(suite/"display-events.json",diagnostics)
    if diagnostics["0"].get("code") not in (0,1) or diagnostics["0"].get("errors","").strip():
        raise RuntimeError("Kernel diagnostic failed. Inspect display-events.json")
    if diagnostics["0"].get("output","").strip():
        raise RuntimeError("GPU, display, PCIe or memory event on current boot. Inspect display-events.json before continuing.")

def launch(set_cap):
    if os.geteuid()==0: raise RuntimeError("Launch as your normal user")
    self_test()
    if not Path("ollabench/runner.py").is_file() or sys.prefix==sys.base_prefix:
        raise RuntimeError("Run from project root with venv active")
    if Path("/run/systemd/shutdown/scheduled").exists():
        raise RuntimeError("Existing scheduled power action. Check before starting.")
    suite=SUITES_DIR/("quality-suite-"+datetime.datetime.now().strftime("%Y%m%d-%H%M%S"))
    suite.mkdir(mode=0o700, parents=True)
    print("Results:",suite,flush=True)
    diagnostic(suite)
    if set_cap:
        gpu=Path("/sys/bus/pci/devices/0000:03:00.0")
        caps=list((gpu/"hwmon").glob("*/power1_cap"))
        if len(caps)!=1: raise RuntimeError("GPU power cap unavailable")
        cap=caps[0]
        if cap.read_text().strip()=="303000000":
            if ((gpu/"vendor").read_text().strip()!="0x1002" or (gpu/"device").read_text().strip()!="0x744c"
                or (cap.parent/"power1_cap_min").read_text().strip()!="272000000"
                or (cap.parent/"pwm1_enable").read_text().strip()!="2"):
                raise RuntimeError("GPU identity or configuration changed")
            print("Applying the 272 W runtime cap for this boot. No permanent changes.",flush=True)
            subprocess.run(["sudo","/usr/bin/tee",str(cap)],input="272000000\n",text=True,check=True)
    precheck()
    script=suite/"quality_runner.py"
    shutil.copyfile(Path(__file__).resolve(),script)
    args=["systemd-run","--user","--unit=ollabench-quality.service","--collect","--service-type=exec",
          "--property=RuntimeMaxSec=121min","--property=TimeoutStopSec=45s",
          "--working-directory="+str(Path.cwd()),"--setenv=PATH="+os.environ["PATH"],
          "/usr/bin/systemd-inhibit","--what=sleep:idle","--mode=block","--why=Local quality test",
          sys.executable,"-u",str(script),"--worker",str(suite)]
    subprocess.run(args,check=True)
    print("Follow with: journalctl --user -fu ollabench-quality.service",flush=True)
    for tick in range(250):
        time.sleep(1)
        if subprocess.run(["systemctl","--user","is-active","--quiet","ollabench-quality.service"]).returncode:
            raise RuntimeError("Worker exited. See journalctl --user -u ollabench-quality.service -n 40")
        files=list(suite.glob("01-*/status.json"))
        if files:
            cid=json.loads(files[0].read_text())["campaign"]
            with sqlite3.connect("file:results/bench.sqlite?mode=ro",uri=True) as db:
                if db.execute("SELECT COUNT(*) FROM requests WHERE campaign=?",(cid,)).fetchone()[0]:
                    print("RUNNING. You can close the terminal and lock the screen. Stay logged in.",flush=True)
                    return
        if tick==12: print("Waiting for first request and any initial cooling...",flush=True)
    raise RuntimeError("Start unconfirmed. Inspect the service log.")

if __name__=="__main__":
    os.umask(0o077)
    signal.signal(signal.SIGTERM,signal.default_int_handler)
    p=argparse.ArgumentParser(description=__doc__)
    mode=p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--self-test",action="store_true")
    mode.add_argument("--run",action="store_true")
    mode.add_argument("--recover",type=Path)
    mode.add_argument("--worker",type=Path,help=argparse.SUPPRESS)
    p.add_argument("--set-272w",action="store_true",help="If currently 303 W, set 272 W for this boot only")
    args=p.parse_args()
    try:
        if args.self_test: self_test()
        elif args.worker: sys.exit(worker(args.worker))
        elif args.recover: recover(args.recover.resolve())
        else: launch(args.set_272w)
    except KeyboardInterrupt: sys.exit(130)
    except Exception as exc:
        print("Stopped:",exc,file=sys.stderr)
        sys.exit(1)
