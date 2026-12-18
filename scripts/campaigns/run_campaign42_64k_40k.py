#!/usr/bin/env python3
"""C42: compare thinking effort with approximately 40K input in a 64K context, without modifying Ollabench."""
import argparse
import csv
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
import tarfile
import time
from dataclasses import asdict
from pathlib import Path

CONTEXT = 65536
OUTPUT = 16384
BASELINE_OUTPUT = 6144
TARGET = 43000
REFERENCE_SHA256 = "7cbe54fbe7479625f4e774949ddfd794fe6b65887cf03b9954d407985bbab428"
SEED = 7900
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


def plan():
    # Calibrated against C40/41: measured input was ~94% of the packing estimate.
    # Aim for ~40,000 real input tokens; exact occupancy is measured by Ollama.
    return [dict(phase="B", context=CONTEXT, occupancy=61,
                 target=TARGET, output=OUTPUT, think=thinking,
                 variant=4000, kind="single", minutes=0, gpu_layers=None)
            for thinking in (False,"low","medium")]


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


def self_test():
    for case in plan():
        text,gold,info=make_task(case,SEED)
        assert info["estimated_input"]<=case["target"]
        assert case["target"]+case["output"]<CONTEXT
        assert info["prompt_sha256"]==REFERENCE_SHA256
        assert make_task(case,SEED)[0]==text
        ev=[v for t in gold["topics"].values() for k,v in t.items() if k.endswith("_id")]
        assert len(set(ev))==32 and all(text.count(v+" |")==1 for v in ev)
        assert all(int(t["a_inicial_id"][1:])<int(t["a_final_id"][1:]) and
                   int(t["b_inicial_id"][1:])<int(t["b_final_id"][1:]) for t in gold["topics"].values())
        answer=dict(topics=gold["topics"],summary="Ejemplo de referencia: "+" ".join(ev[:3])+".")
        assert grade(json.dumps(answer),gold)["perfect"]
        assert grade(json.dumps(answer),gold)["fields_total"]==88
        answer["topics"]=json.loads(json.dumps(gold["topics"]))
        first=next(iter(answer["topics"]))
        answer["topics"][first]["acuerdo_final"]=not answer["topics"][first]["acuerdo_final"]
        assert grade(json.dumps(answer),gold)["fields_correct"]==87
        assert not grade('{"topics":{},"topics":{}}',gold)["valid_json_object"]
        assert not grade("[]",gold)["valid_json_object"]
        print(f'think={case["think"]} output={case["output"]} · ~{info["estimated_input"]} input · '
              f'{len(re.findall(r"M[0-9]{5} [|]",text))} messages · 88 fields')
    # Verify the narrow continuation policy with simulated terminal responses.
    case=plan()[-1]
    normal=dict(loaded=True,placement="gpu",http_status=200,
                done_reason="stop",prompt_eval_count=40000,eval_count=4000,
                reasoning_chars=1200)
    assert completion_status(case,normal,None)=="complete"
    exhausted=dict(normal,done_reason="length",eval_count=OUTPUT)
    assert completion_status(case,exhausted,"budget exhausted during reasoning")=="budget_exhausted"
    for broken in (dict(exhausted,placement="mixed"),
                   dict(exhausted,client_still_active=True),
                   dict(exhausted,eval_count=500),
                   dict(exhausted,prompt_eval_count=CONTEXT),
                   dict(exhausted,http_status=500),
                   dict(exhausted,done_reason="stop")):
        try:
            completion_status(case,broken,"budget exhausted during reasoning")
        except RuntimeError:
            pass
        else:
            raise AssertionError("Unsafe continuation accepted")
    print("C42 self-tests passed (identical extended prompt, scoring, terminal-length policy).")


def completion_status(case, stats, native_error):
    """Distinguish a verified output cap from any resource or integrity failure."""
    tokens, generated = stats.get("prompt_eval_count"), stats.get("eval_count")
    budget = case["output"]
    if (stats.get("loaded") is not True or stats.get("placement")!="gpu"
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
    return subprocess.check_output(args, text=True, stderr=subprocess.STDOUT).strip()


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
        raise RuntimeError("Ollama configured environment differs from C42 defaults")
    return dict(gpu=readings, service={k:env[k] for k in EXPECTED_SERVICE},
                kernel=cmd("uname","-r"), service_config=cmd("systemctl","cat","ollama.service"))


def run():
    # Allow execution from ~/Downloads with the existing project as working directory.
    root = Path.cwd()
    if not (root/"ollabench"/"runner.py").is_file() or not (root/"configs/benchmark-c19.toml").is_file():
        raise RuntimeError("Run from ~/Projects/BenchmarkQwen3827B in its venv")
    sys.path.insert(0, str(root))
    from ollabench import runner
    from ollabench.config import load
    from ollabench.report import generate
    from ollabench.store import Store, lock

    cfg = load("configs/benchmark-c19.toml")
    if (cfg.model != "qwen3.8:27b" or cfg.endpoint != "http://127.0.0.1:11434"
            or cfg.vram_warn_gib != 3 or cfg.vram_critical_gib != 2
            or cfg.ram_warn_gib != 6 or cfg.ram_critical_gib != 4
            or cfg.seed != SEED or CONTEXT not in cfg.contexts or BASELINE_OUTPUT not in cfg.outputs):
        raise RuntimeError("Unexpected benchmark-c19.toml safety or model configuration")
    if (cfg.dedicated != "0000:03:00.0" or cfg.integrated != "0000:0e:00.0"
            or cfg.warning_samples > 3 or cfg.sample_seconds > 1
            or cfg.request_seconds > 300 or cfg.gpu_edge_warn_c > 80
            or cfg.gpu_edge_critical_c > 90 or cfg.gpu_junction_warn_c > 100
            or cfg.gpu_junction_critical_c > 105 or cfg.gpu_mem_warn_c > 90
            or cfg.gpu_mem_critical_c > 100 or cfg.thermal_missing_samples > 3):
        raise RuntimeError("Unexpected hardware monitoring configuration")
    if not Path("results/bench.sqlite").is_file():
        raise RuntimeError("Existing benchmark database not found")
    initial = check_setup()
    print("GPU and service configuration verified; no settings will be modified.", flush=True)
    cases = plan()
    for case in cases:
        if make_task(case,cfg.seed)[2]["prompt_sha256"] != REFERENCE_SHA256:
            raise RuntimeError("C42 comparison corpus hash mismatch")
    original_task, original_evaluate = runner.task, runner.evaluate

    class QualityFailure(RuntimeError):
        pass

    with lock():
        db = Store("results/bench.sqlite")
        runner.recover(db)
        meta = runner.preflight(cfg)
        if meta["blocked"]:
            raise RuntimeError(" / ".join(meta["blocked"]))
        for warning in meta["warnings"]:
            print("Warning:", warning, flush=True)
        if any(mode not in meta["ollama"]["modes"] for mode in (False,"low","medium")) or meta["ollama"]["limit"] < CONTEXT:
            raise RuntimeError("Required context or thinking control unavailable")
        notes = [
            "Extended C41 conversation: same stance ground truth, approximately 40K input at 64K context, three cold requests.",
            "88 objectively scored fields per request; disabled/low/medium share a 16384 generation cap. Target packing estimate 43000 aims for measured 40000; actual input is recorded.",
            "Synthetic background repeats neutral messages; 32 position-bearing messages per conversation. Summary semantic quality requires manual review.",
            "Standard report score is a coarse 0–5 display. See long40k-quality.json and long40k-quality.csv for exact results.",
            "Each request starts cold, with verified model unload between requests. A verified length termination is a recorded quality/budget failure; all other integrity failures stop.",
        ]
        cid = db.create("full", asdict(cfg), meta, cases, notes)
        print(f"Campaign {cid}", flush=True)
        evidence = Path("thermal-test") / f"long40k-campaign-{cid}"
        evidence.mkdir(parents=True, exist_ok=False)
        shutil.copy2(Path(__file__).resolve(), evidence/"run_campaign42_64k_40k.py")
        shutil.copy2("configs/benchmark-c19.toml", evidence/"benchmark-c19.toml")
        (evidence/"initial-configuration.json").write_text(json.dumps(initial, indent=2))
        corpus = []
        for case in cases:
            prompt, labels, info = make_task(case, cfg.seed)
            if info["prompt_sha256"] != REFERENCE_SHA256:
                raise RuntimeError("Generated prompt does not match C42 reference")
            corpus.append(dict(case=case, prompt=prompt, expected=labels, **info))
        (evidence/"corpus.json").write_text(json.dumps(corpus, ensure_ascii=False, indent=2))
        records = []

        def eval_analysis(case, stats, expected):
            # Score independently, then invoke native integrity checks without replacing
            # or suppressing their resource/context/truncation gates.
            result = grade(stats.get("answer",""), expected)
            result.update(variant=case["variant"], target_occupancy=case["occupancy"],
                          raw_answer=stats.get("answer",""), reasoning_chars=stats.get("reasoning_chars"),
                          think=case["think"], output_budget=case["output"], outcome="unverified",
                          thinking_trace_verified=bool(stats.get("reasoning_chars")) == (case["think"] is not False),
                          measured_prompt_tokens=stats.get("prompt_eval_count"),
                          generated_tokens=stats.get("eval_count"), elapsed_s=stats.get("elapsed_s"),
                          placement=stats.get("placement"), done_reason=stats.get("done_reason"),
                          integrity_verified=False)
            records.append(result)
            (evidence/"long40k-quality.json").write_text(json.dumps(records, indent=2))
            native_error = None
            try:
                original_evaluate(case, stats, {})
            except RuntimeError as exc:
                # The only native exception that can become an ordinary test outcome.
                if str(exc)!="budget exhausted during reasoning":
                    raise
                native_error=str(exc)
            finally:
                stats["correct"] = False
                stats["score"] = min(4, int(5*result["accuracy"]))
                stats["analysis_quality"] = result
            outcome=completion_status(case,stats,native_error)
            result["integrity_verified"]=True
            result["outcome"]=outcome
            if outcome=="budget_exhausted" or not result["thinking_trace_verified"]:
                result["perfect"]=False
            stats["correct"]=result["perfect"]
            stats["score"]=5 if result["perfect"] else min(4,int(5*result["accuracy"]))
            (evidence/"long40k-quality.json").write_text(json.dumps(records,indent=2))
            if outcome=="budget_exhausted":
                raise QualityFailure("generation budget exhausted (verified terminal length)")
            if not result["thinking_trace_verified"]:
                raise QualityFailure("requested thinking mode trace unverified despite terminal response")
            if not result["perfect"]:
                raise QualityFailure("analysis mismatch or malformed JSON")


        runner.task, runner.evaluate = make_task, eval_analysis
        engine = runner.Runner(cfg, db, cid, meta)
        state, reason, failures = "completed", None, 0
        db.state(cid, "running")
        try:
            engine.monitor.start()
            for step, case in enumerate(cases):
                engine.monitor.check()
                engine.release()
                engine.monitor.check()
                try:
                    engine.request(case, step, 0)
                except QualityFailure:
                    row = db.sql("SELECT state FROM requests WHERE campaign=? AND step=? AND seq=?",
                                 (cid,step,0)).fetchone()
                    if not row or row[0] != "failed":
                        raise RuntimeError("Quality failure not durably recorded")
                    engine.monitor.check()
                    failures += 1
                    print("Recorded answer-quality or budget failure; continuing only after safety checks.", flush=True)
            engine.release()
            engine.monitor.check()
            if failures:
                reason = f"Long-context comparison completed with {failures} non-perfect or budget-limited requests; see exact scoring."
        except BaseException as exc:
            state, reason = "failed", str(exc) or type(exc).__name__
            try:
                engine.release()
            except BaseException as cleanup:
                reason += f". Cleanup: {cleanup}. {runner.RECOVERY}"
        finally:
            engine.monitor.close()
            db.state(cid, state, reason)
            runner.task, runner.evaluate = original_task, original_evaluate

        if records:
            with (evidence/"long40k-quality.csv").open("w",newline="") as f:
                w = csv.DictWriter(f, fieldnames=list(records[0]))
                w.writeheader()
                w.writerows(records)
        try:
            (evidence/"final-configuration.json").write_text(json.dumps(check_setup(),indent=2))
        except Exception as exc:
            (evidence/"final-configuration-error.txt").write_text(str(exc))
        # Report may have limited understanding of this custom experiment.
        try:
            print(generate(db, cid, "results"), flush=True)
        except Exception as exc:
            print("Report generation failed:", exc, flush=True)
            (evidence/"report-error.txt").write_text(str(exc))
        try:
            (evidence/"final-ollama-ps.txt").write_text(cmd("ollama","ps")+"\n")
        except Exception as exc:
            (evidence/"final-ollama-ps.txt").write_text(str(exc))
        (evidence/"status.json").write_text(json.dumps(dict(campaign=cid,state=state,
                                                             reason=reason,quality_failures=failures)))
        archive = Path(f"thermal-test/archives/thermal-campaign-{cid}.tar.gz")
        archive.parent.mkdir(exist_ok=True)
        with tarfile.open(archive, "x:gz") as t:
            for path in (Path("results")/f"campaign-{cid}", evidence):
                if path.exists():
                    t.add(path,arcname=str(path))
        with tarfile.open(archive,"r:gz") as t:
            assert any(n.endswith("status.json") for n in t.getnames())
        print(f"{state}: {reason or 'all batches perfect'}")
        print(f"Archive: {root/archive} ({archive.stat().st_size/1024:.1f} KiB)")
        return int(state != "completed")


if __name__ == "__main__":
    os.umask(0o077)
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--self-test", action="store_true", help="No inference; validate generator and scoring.")
    args = p.parse_args()
    try:
        if args.self_test:
            self_test()
        else:
            sys.exit(run())
    except KeyboardInterrupt:
        print("Interrupted. Verify ollama ps and GPU state.",file=sys.stderr)
        sys.exit(130)
    except Exception as exc:
        print(f"Stopped: {exc}",file=sys.stderr)
        sys.exit(1)
