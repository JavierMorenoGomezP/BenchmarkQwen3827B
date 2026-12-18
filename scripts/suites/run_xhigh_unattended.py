#!/usr/bin/env python3
"""Unattended xhigh suite: 16K–96K context, durable group archives, monitored cooldowns."""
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
import pwd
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


def make_task(case, seed):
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


def grade(answer, expected):
    gold = expected["topics"]
    try:
        actual = json.loads(answer,object_pairs_hook=strict_object)
        valid = isinstance(actual,dict)
    except (ValueError,TypeError):
        actual,valid = {},False
    if not valid:
        actual = {}
    topics = actual.get("topics")
    if not isinstance(topics,dict):
        topics = {}
    schema = valid and set(actual)=={"topics","summary"} and set(topics)==set(gold)
    correct = total = positions = ids = relations = 0
    errors = []
    for k,target in gold.items():
        val = topics.get(k)
        if not isinstance(val,dict):
            val = {}
        schema = schema and set(val)==set(target)
        for field,want in target.items():
            total+=1
            got=val.get(field)
            ok=type(got) is type(want) and got==want
            schema=schema and type(got) is type(want)
            if ok:
                correct+=1
                if field.endswith("_id"):
                    ids+=1
                elif type(want) is bool:
                    relations+=1
                else:
                    positions+=1
            else:
                errors.append({"topic":k,"field":field,"expected":want,"actual":got})
    summary = actual.get("summary")
    summary = summary if isinstance(summary,str) else ""
    words=len(summary.split())
    cited=set(re.findall(r"\bM\d{5}\b",summary))
    evidence={v for t in gold.values() for k,v in t.items() if k.endswith("_id")}
    summary_ok=0<words<=200 and len(cited)>=3 and cited<=evidence
    return dict(valid_json_object=valid,schema_complete=bool(schema),
                fields_total=total,fields_correct=correct,position_correct=positions,
                evidence_ids_correct=ids,relationship_correct=relations,
                accuracy=correct/total,errors=errors,summary_words=words,
                summary_citations=sorted(cited),summary_unknown_citations=sorted(cited-evidence),
                summary_format_pass=summary_ok,summary=summary,
                perfect=bool(schema and correct==total and summary_ok))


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



# k in the requested input is decimal (40K=40,000); context is binary.
# Stage deadlines are cumulative: unused early minutes remain available later.
# Each stage tries all mandatory cases before repeating, with new synthetic corpora.
GROUPS = [
    ("small", 42, [(16384,4000,10240),(32768,8000,20480),(32768,12000,16384)]),
    ("64k-baseline", 96, [(65536,20000,16384),(65536,30000,16384),(65536,40000,16384)]),
    ("64k-expanded", 165, [(65536,20000,40960),(65536,30000,28672),(65536,40000,20480)]),
    ("96k-lower", 214, [(98304,40000,32768),(98304,50000,32768)]),
    ("96k-upper", 262, [(98304,60000,30720),(98304,67000,22528)]),
]
WORK_MINUTES = 262
COOL_MIN = 75
COOL_MAX = 240
COOL_LIMITS = {"gpu_edge_c":50, "gpu_junction_c":60, "gpu_mem_c":65}
MAX_REQUEST = 1450

def new_case(spec, variant):
    context, goal, budget = spec
    # C42: 39,060 observed from estimated 41,702. Add packing slack once.
    target = round(goal / 0.936) + 1100
    # Match the 1,057-message C42 control exactly on the first 40K pass.
    if goal==40000 and variant==4000:
        target=43000
    return dict(phase="B", context=context, occupancy=round(100*goal/context),
                target=target, input_goal=goal, output=budget, think="xhigh",
                variant=variant, kind="single", minutes=0, gpu_layers=None)

def request_limit(case):
    # Allow for ~40 tokens/s decode and slow prefill, without disabling any watchdog.
    return min(MAX_REQUEST, math.ceil(case["output"]/40 + case["input_goal"]/400 + 60))

def reserve(case):
    return request_limit(case) + COOL_MAX + 45

def full_plan():
    return [[new_case(s, 4000) for s in specs] for _,_,specs in GROUPS]

def validate_case(case):
    prompt,gold,info=make_task(case,SEED)
    assert info["estimated_input"] <= case["target"]
    # Conservative reserve in addition to the calibrated input estimate.
    assert case["target"]+case["output"]+512 <= case["context"], case
    assert len({v for t in gold["topics"].values() for k,v in t.items() if k.endswith("_id")}) == 32
    return prompt,gold,info

def self_test():
    for (name,end,_), cases in zip(GROUPS,full_plan()):
        print(f"{name}, cumulative deadline {end} min")
        for case in cases:
            prompt,gold,info=validate_case(case)
            assert make_task(case,SEED)[0] == prompt
            ev=[v for t in gold["topics"].values() for k,v in t.items() if k.endswith("_id")]
            assert all(prompt.count(v+" |")==1 for v in ev)
            answer=dict(topics=gold["topics"],summary="Ejemplo de referencia: "+" ".join(ev[:3])+".")
            assert grade(json.dumps(answer),gold)["perfect"]
            assert grade(json.dumps(answer),gold)["fields_total"]==88
            assert not grade('{"topics":{},"topics":{}}',gold)["valid_json_object"]
            print(f'  {case["context"]:6} ctx, goal {case["input_goal"]:5}, '
                  f'est {info["estimated_input"]:5}, budget {case["output"]:5}, timeout {request_limit(case)}s')
    case=full_plan()[-1][-1]
    normal=dict(loaded=True,placement="gpu",effective_context=case["context"],http_status=200,
                done_reason="stop",prompt_eval_count=67000,eval_count=4000,reasoning_chars=1200)
    assert completion_status(case,normal,None)=="complete"
    exhausted=dict(normal,done_reason="length",eval_count=case["output"])
    assert completion_status(case,exhausted,"budget exhausted during reasoning")=="budget_exhausted"
    for broken in (dict(exhausted,placement="mixed"),
                   dict(exhausted,effective_context=65536),
                   dict(exhausted,client_still_active=True),
                   dict(exhausted,eval_count=500),
                   dict(exhausted,prompt_eval_count=case["context"]),
                   dict(exhausted,http_status=500),
                   dict(exhausted,done_reason="stop")):
        try:
            completion_status(case,broken,"budget exhausted during reasoning")
        except RuntimeError:
            pass
        else:
            raise AssertionError("Unsafe continuation accepted")
    # Verify all required first-round cases collectively fit their stage budgets.
    for i,(_,end,_) in enumerate(GROUPS):
        available=(end-(GROUPS[i-1][1] if i else 0))*60
        assert sum(reserve(c) for c in full_plan()[i]) <= available, (i,available)
    assert GROUPS[-1][1]==WORK_MINUTES
    assert min(WORK_MINUTES-reserve(c)/60 for c in full_plan()[-1]) >= 240
    assert make_task(full_plan()[1][-1],SEED)[2]["prompt_sha256"]=="7cbe54fbe7479625f4e774949ddfd794fe6b65887cf03b9954d407985bbab428"
    assert make_task(full_plan()[1][-1],SEED)[0]==make_task(full_plan()[2][-1],SEED)[0]
    assert make_task(full_plan()[1][-1],SEED)[0]==make_task(full_plan()[3][0],SEED)[0]
    print("Offline suite checks passed.")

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
    if "xhigh" not in meta["ollama"]["modes"] or meta["ollama"]["limit"]<98304:
        raise RuntimeError("xhigh or 96K unavailable")
    if meta["ollama"]["tag"].get("digest")!=MODEL_DIGEST:
        raise RuntimeError("Model changed since C42")
    if not shutil.which("ollama"):
        raise RuntimeError("Cannot locate ollama CLI")
    if shutil.disk_usage(root).free < 2*1024**3:
        raise RuntimeError("Need at least 2 GiB free disk space for telemetry/checkpoints")
    return cfg,init,meta

def cooldown(engine):
    """Monitor remains running while unloaded. No forced fan or power changes."""
    start=time.monotonic()
    last={}
    while True:
        engine.monitor.check()
        row=engine.monitor.latest()
        last=json.loads(row["data"])
        elapsed=time.monotonic()-start
        cool=all(isinstance(last.get(k),(float,int)) and last[k]<=v for k,v in COOL_LIMITS.items())
        if elapsed>=COOL_MIN and cool:
            break
        if elapsed>=COOL_MAX:
            # Warm starts allowed only below these deliberately tighter limits.
            if not all(isinstance(last.get(k),(float,int)) and last[k]<=v for k,v in
                       {"gpu_edge_c":60,"gpu_junction_c":75,"gpu_mem_c":78}.items()):
                raise RuntimeError("GPU not sufficiently cooled after four minutes")
            break
        time.sleep(2)
    return dict(seconds=round(time.monotonic()-start,1),
                reached_target=cool,temps={k:last.get(k) for k in COOL_LIMITS})

def group_run(db, base_cfg, name, number, specs, deadline, suite):
    from ollabench import runner
    from ollabench.report import generate
    # Precreate only finite plan rows. Deadline logic decides how many are actually started.
    # Each cycle varies the corpus. Reuse its variant for the paired budget comparison.
    cases=[new_case(spec,4000+cycle) for cycle in range(20) for spec in specs]
    # One shared stage timeout in metadata. Each request uses its own
    # per-request timeout override. Monitor retains unchanged hardware config.
    cfg=replace(base_cfg,request_seconds=max(request_limit(c) for c in cases))
    init=check_setup()
    journal_access()
    meta=runner.preflight(cfg)
    if meta["blocked"]: raise RuntimeError(" / ".join(meta["blocked"]))
    if meta["ollama"]["tag"].get("digest") != MODEL_DIGEST or "xhigh" not in meta["ollama"]["modes"]:
        raise RuntimeError("Model or capabilities changed")
    notes=["Unattended xhigh synthetic conversation suite, cold requests, q4_0 KV.",
           "Knobs changed per request: context, input target, output budget, synthetic variant.",
           "88 exact fields, plus format/citation checks; prose semantics require manual review.",
           "Only verified terminal answer-quality/budget failures permit continuation.",
           "Each request uses an extended timeout; original memory and temperature protections unchanged.",
           "Planned but unstarted rows are normal when the time budget is reached."]
    cid=db.create("full",asdict(cfg),meta,cases,notes)
    folder=suite/f"{number:02d}-{name}-campaign-{cid}"
    folder.mkdir()
    archive=suite/f"{number:02d}-{name}-campaign-{cid}.tar.gz"
    report_dir=Path("results")/f"campaign-{cid}"
    print(f"Campaign {cid}, group {name}",flush=True)
    shutil.copy2(Path(__file__).resolve(),folder/"suite.py")
    shutil.copy2("configs/benchmark-c19.toml",folder/"benchmark-c19.toml")
    atomic_json(folder/"initial-configuration.json",init)
    atomic_json(folder/"plan.json",cases)
    records=[]; corpora=[]; cooling=[]
    status=dict(campaign=cid,group=name,state="running",reason=None,completed_requests=0)
    original_task,original_evaluate=runner.task,runner.evaluate
    class QualityFailure(RuntimeError): pass
    def evaluate(case,stats,expected):
        result=grade(stats.get("answer",""),expected)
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
                      thinking_trace_verified=bool(stats.get("reasoning_chars")))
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
        if not all(isinstance(first.get(k),(float,int)) and first[k]<=v for k,v in COOL_LIMITS.items()):
            status["initial_cooldown"]=cooldown(engine)
        for step,case in enumerate(cases):
            engine.monitor.check()
            # First round must attempt every requested configuration, unless the absolute
            # time limit cannot accommodate it. Later cycles fill the remaining slot.
            future=cases[step:len(specs)] if step<len(specs) else [case]
            needed=sum(reserve(c) for c in future)
            if time.monotonic()+needed > deadline:
                if step<len(specs):
                    print("Insufficient time reserved for all remaining first-round requests.",flush=True)
                    # Try remaining first-round cases individually rather than drop the whole stage.
                    if time.monotonic()+reserve(case)>deadline:
                        status["time_limited"]=True
                        break
                else:
                    status["time_limited"]=True
                    break
            engine.release()
            engine.monitor.check()
            check_setup()
            if shutil.disk_usage(suite).free < 512*1024**2: raise RuntimeError("Low disk space")
            prompt,gold,info=validate_case(case)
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
            status["completed_requests"]=step+1
            status["quality_failures"]=failures
            # First preserve completed response, THEN unload; even a release failure
            # must leave its preceding response available.
            checkpoint()
            engine.release()
            engine.monitor.check()
            cooling.append(dict(step=step,**cooldown(engine)))
            status["active_step"]=None
            checkpoint()
        engine.release()
        engine.monitor.check()
        status.update(state="completed",reason=f"{failures} verified quality/budget failures")
        if status["completed_requests"] < len(specs):
            status.update(state="failed",reason="Stage time insufficient to complete the first round")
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
                  stage_deadlines_min=[(a,b) for a,b,_ in GROUPS],work_minutes=WORK_MINUTES)
    atomic_json(suite/"suite-status.json",overview)
    try:
        cfg,init,meta=precheck()
        from ollabench import runner
        from ollabench.store import Store,lock
        overview["state"]="running"
        atomic_json(suite/"suite-status.json",overview)
        with lock():
            db=Store("results/bench.sqlite")
            runner.recover(db)
            for i,(name,minutes,specs) in enumerate(GROUPS,1):
                deadline=start+minutes*60
                result=group_run(db,cfg,name,i,specs,deadline,suite)
                overview["groups"].append(result)
                atomic_json(suite/"suite-status.json",overview)
                if result["state"]!="completed":
                    raise RuntimeError(f"Hard stop in {name}: {result['reason']}")
                if result["completed_requests"]<len(specs):
                    print("Stage incomplete due to deadline; no additional risk escalation.",flush=True)
                    raise RuntimeError("Required first-round tests could not all be attempted")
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
        if dirs:
            last=dirs[-1]
            atomic_json(last/"suite-status.json",overview)
            stat=json.loads((last/"status.json").read_text())
            archive_group(last,suite/(last.name+".tar.gz"),Path("results")/f"campaign-{stat['campaign']}")
        print(f"Results: {suite}. Automatic shutdown requested by systemd supervisor.",flush=True)
        os.sync()
    return int(overview["state"]!="completed")

def recover(suite):
    # After an unexpected reboot, regenerate group archive(s) including the last
    # committed in-progress rows. No inference and no service changes.
    if not suite.name.startswith("xhigh-suite-") or suite.parent != SUITES_DIR:
        raise RuntimeError("Select a directory under results/suites from the project root")
    if subprocess.run(["systemctl","is-active","--quiet","ollabench-xhigh.service"]).returncode==0:
        raise RuntimeError("The benchmark is still running")
    for folder in sorted(p for p in suite.iterdir() if p.is_dir() and (p/"status.json").is_file()):
        status=json.loads((folder/"status.json").read_text())
        cid=status["campaign"]
        db_export(cid,folder/"database-rows-recovered.json")
        archive_group(folder,suite/(folder.name+".tar.gz"),Path("results")/f"campaign-{cid}")
        print("Recovered",folder.name)

def launch():
    # No password is stored. The system service runs a fixed supervisor.
    if os.geteuid()==0: raise RuntimeError("Launch as your ordinary user, not sudo")
    precheck()
    self_test()
    root=Path.cwd()
    stamp=datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    suite=SUITES_DIR/("xhigh-suite-"+stamp)
    suite.mkdir(mode=0o700, parents=True)
    # Copy the script to a durable location with the results, so Downloads edits do not affect it.
    script=suite/"run_xhigh_unattended.py"
    shutil.copy2(Path(__file__).resolve(),script)
    user=pwd.getpwuid(os.getuid())
    python=str(Path(sys.executable).absolute())
    for name in ("/usr/bin/systemd-inhibit","/usr/bin/systemd-run","/usr/bin/setpriv",
                 "/usr/bin/env","/usr/bin/timeout","/usr/bin/bash","/usr/sbin/shutdown"):
        if not os.access(name,os.X_OK): raise RuntimeError(f"Missing executable: {name}")
    if Path("/run/systemd/shutdown/scheduled").exists():
        raise RuntimeError("A shutdown is already scheduled. No changes made.")
    # Only the fixed wrapper has privileges. Paths are separate argv entries.
    # No user-writable code is run until after setpriv drops privileges.
    # A fallback is scheduled first, so an unexpected supervisor exit still has a deadline.
    supervisor=r"""
set -u
trap 'exit 143' TERM
if test -e /run/systemd/shutdown/scheduled; then exit 73; fi
/usr/sbin/shutdown -P +270 || exit 74
/usr/bin/timeout --signal=INT --kill-after=45s 264m "$@"
result=$?
/usr/sbin/shutdown -P +3 || echo 'Early shutdown scheduling failed. Check fallback.'
exit "$result"
"""
    unit="ollabench-xhigh.service"
    args=["sudo","/usr/bin/systemd-run",f"--unit={unit}","--service-type=exec",
          "--collect","--expand-environment=no","--property=TimeoutStopSec=45s",
          "--property=KillMode=control-group","/usr/bin/systemd-inhibit",
          "--what=sleep:idle","--mode=block","--why=Ollama unattended benchmark",
          "/usr/bin/bash","-c",supervisor,"ollabench-supervisor",
          "/usr/bin/setpriv",f"--reuid={os.getuid()}",f"--regid={os.getgid()}",
          "--init-groups","--no-new-privs","/usr/bin/env","-i","-C",str(root),
          "LANG=C.UTF-8",f"HOME={user.pw_dir}",f"USER={user.pw_name}",f"LOGNAME={user.pw_name}",
          f"VIRTUAL_ENV={sys.prefix}",f"PATH={sys.prefix}/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin",
          python,"-u",str(script),"--worker",str(suite)]
    print(f"Results: {suite}",flush=True)
    print("Save all work. Starting the service arms automatic shutdown even on benchmark failure.",flush=True)
    print("To cancel the run and shutdown: sudo systemctl stop ollabench-xhigh.service ; sudo shutdown -c",flush=True)
    subprocess.run(args,check=True)
    print("Follow with: journalctl -fu ollabench-xhigh.service",flush=True)
    for tick in range(300):
        time.sleep(1)
        if subprocess.run(["systemctl","is-active","--quiet",unit]).returncode:
            print("Service exited. Check journalctl -u ollabench-xhigh.service -n 40 and sudo shutdown --show.",flush=True)
            print("If shutdown is pending, sudo shutdown -c cancels it.",flush=True)
            return 1
        if tick in (15,60,120,180,240):
            print("Waiting for preflight, initial cooling or first request. The poweroff fallback may be armed.",flush=True)
        if list(suite.glob("01-*/corpus.json")):
            with sqlite3.connect("file:results/bench.sqlite?mode=ro",uri=True) as conn:
                path=next(suite.glob("01-*/status.json"))
                cid=json.loads(path.read_text())["campaign"]
                if conn.execute("SELECT COUNT(*) FROM requests WHERE campaign=?",(cid,)).fetchone()[0]:
                    print("RUNNING: first request recorded. Background service active. Automatic shutdown armed.",flush=True)
                    return 0
    print("Startup not confirmed after 5 minutes. Inspect the service log before leaving. Shutdown may be armed.",flush=True)
    return 1

if __name__=="__main__":
    os.umask(0o077)
    signal.signal(signal.SIGTERM,signal.default_int_handler)
    p=argparse.ArgumentParser(description=__doc__)
    modes=p.add_mutually_exclusive_group(required=True)
    modes.add_argument("--self-test",action="store_true")
    modes.add_argument("--run",action="store_true",help="Start supervised unattended suite and auto-poweroff")
    modes.add_argument("--worker",type=Path,help=argparse.SUPPRESS)
    modes.add_argument("--recover",type=Path,help="Export committed data after interrupted suite; no inference")
    args=p.parse_args()
    try:
        if args.self_test: self_test()
        elif args.run: sys.exit(launch())
        elif args.worker: sys.exit(worker(args.worker))
        else: recover(args.recover.resolve())
    except KeyboardInterrupt:
        print("Interrupted",file=sys.stderr); sys.exit(130)
    except Exception as exc:
        print("Stopped:",exc,file=sys.stderr); sys.exit(1)
