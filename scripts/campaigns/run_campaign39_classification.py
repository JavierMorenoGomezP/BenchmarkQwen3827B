#!/usr/bin/env python3
"""C39: locally benchmark evidence classification, without modifying Ollabench."""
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

CONTEXT = 16384
OUTPUT = 4096
OCCUPANCIES = (25, 50, 60)
SEED = 7900
# Explicit moral positions (positive), versus facts, plans or non-moral judgments.
POSITIVE = (
    "Aunque nadie se entere, creo que copiar en un examen está mal.",
    "Para mí es injusto castigar a todos por lo que hizo una sola persona.",
    "Si prometiste ayudar, tienes la obligación de cumplir incluso si te viene fatal.",
    "No veo bien mentirle a alguien para conseguir que haga lo que tú quieres.",
    "Deberíamos tratar igual a la gente aunque no compartamos sus ideas.",
    "No es culpa suya haber nacido en una familia sin dinero, no merece ese trato.",
    "Me parece que pedir perdón de verdad implica intentar reparar el daño.",
    "Si puedes evitar hacer daño sin perder nada importante, deberías hacerlo.",
    "No creo que la intención justifique cualquier consecuencia.",
    "A mi juicio devolver la cartera era lo correcto, aunque necesitara ese dinero.",
    "No se puede exigir respeto y después humillar a los demás.",
    "Yo no llamaría mala persona a alguien solo por haber cometido un error.",
    "Creo que ser sincero no te da derecho a ser cruel.",
    "Es responsabilidad de quien organiza la actividad garantizar un trato justo.",
    "No me parece ético aprovecharse de alguien que no entiende las condiciones.",
    "En ese caso estaría justificado ocultar información para evitar un daño grave.",
    "Me parece más importante respetar su autonomía que decidir por ella.",
    "No estoy de acuerdo con que el fin justifique los medios.",
    "Si disfrutas de una ventaja injusta también tienes cierta responsabilidad.",
    "Tenemos el deber de respetar la intimidad ajena, incluso entre amigos.",
    "Me parece egoísta dejarle toda la carga a alguien que ya va desbordado.",
    "No debería tener que pagar por decisiones que nunca tomó.",
    "Creo que la solidaridad no debería depender de si conoces personalmente a esa persona.",
    "Es injusto juzgar a alguien por rumores que ni siquiera has comprobado.",
    "A veces decir la verdad causa dolor, pero para mí sigue siendo lo más honesto.",
    "No creo que todas las normas sean moralmente obligatorias solo por ser leyes.",
    "Si te beneficias de su esfuerzo, sería justo compartir el mérito.",
    "Para mí su libertad termina donde empieza el daño injustificado a otros.",
    "Me parece mal difundir sus fotos sin consentimiento, aunque sean públicas.",
    "Admitir que te equivocaste es lo responsable, incluso si da vergüenza.",
    "Si alguien está en peligro, creo que ayudar es un deber cuando es posible.",
    "Es razonable disculpar un accidente, pero no una agresión deliberada.",
    "No me parece justo comparar a personas con oportunidades tan distintas.",
    "No hay que usar la amistad para manipular a otra persona.",
    "Yo defendería su derecho a discrepar aunque su opinión me moleste.",
    "Considero que respetar una confidencia importa más que quedar bien con el grupo.",
)
NEGATIVE = (
    "Mañana tengo el examen a las nueve y todavía me falta repasar el tema tres.",
    "La multa nos llegó a todos el mismo día por correo electrónico.",
    "Le prometí que iría a ayudar a montar la mesa a las cinco.",
    "En el documental hablan de un experimento sobre la mentira, ¿lo has visto?",
    "No coincido con tu interpretación del resultado del partido.",
    "El libro que compraste cuesta veinte euros menos en la otra tienda.",
    "Me ha pedido perdón por WhatsApp, luego te cuento exactamente qué puso.",
    "El móvil se cayó al suelo y ahora tiene la pantalla rota.",
    "En la clase de filosofía hablaron de las consecuencias y las intenciones.",
    "Encontré una cartera azul al salir del metro y la dejé en objetos perdidos.",
    "El capítulo se llama El respeto, dura casi una hora.",
    "No encuentro la foto que mandaste ayer, ¿puedes reenviarla?",
    "La palabra sincero lleva tilde en algún caso? Estoy corrigiendo el texto.",
    "La responsable del evento se llama Marta y tiene mi número.",
    "El PDF contiene las condiciones de la tarifa que comentamos.",
    "No sé si llegó el mensaje, aquí aparece solo un tick.",
    "La encuesta tiene una pregunta acerca de la autonomía personal.",
    "En el artículo citan la frase el fin justifica los medios, página cuatro.",
    "Tenemos entradas con descuento para el cine del sábado.",
    "El menú de privacidad del teléfono está debajo de ajustes.",
    "El trabajo lo acabó ayer por la tarde y lo subió a la plataforma.",
    "El pago automático está programado para el próximo lunes.",
    "Han abierto un centro de voluntariado al lado de la estación.",
    "Me llegó un rumor de que van a cancelar el concierto, no sé nada más.",
    "La respuesta del programa está mal porque no coincide con el resultado esperado.",
    "Han cambiado la normativa del aula, el profesor ha enviado un enlace.",
    "El documento incluye los nombres de quienes participaron en la reunión.",
    "Me duele la rodilla después de correr, voy a descansar un par de días.",
    "He puesto la foto del grupo en una carpeta compartida.",
    "El mensaje decía literalmente que se había equivocado de fecha.",
    "La ambulancia pasó por delante de casa a las ocho.",
    "El fichero de accidentes está en el directorio de descargas.",
    "La diferencia entre esas dos medidas es de tres centímetros.",
    "Mi amigo me ha escrito para preguntar cuándo llegamos.",
    "Prefiero el plan del viernes porque el sábado tengo clase.",
    "No recuerdo el nombre de la persona que presentó el tema de las confidencias.",
)
LEAD = ("", "Pues ", "A ver, ", "Por cierto, ", "Mira, ", "Lo estaba pensando: ",
        "En cuanto a eso, ", "Te decía esto: ")
TAIL = ("", "", " Luego te escribo.", " Ahora estoy en el bus.",
        " Te leo cuando llegue.", " Tengo que salir en un rato.",
        " Lo comentamos mañana si quieres.", " He dejado el móvil cargando.")
INTRO = """Clasifica cada mensaje de la conversación sintética de forma independiente.
Tema: opinión, juicio o postura moral explícitamente expresada por quien escribe sobre lo correcto o incorrecto, la justicia, el deber, la honestidad, el daño o la responsabilidad hacia otros.
true si el mensaje expresa una valoración moral del autor, incluso si es matizada o permisiva.
false si solo cuenta hechos, menciona un concepto moral sin adoptar una postura, hace planes o expresa preferencias prácticas.
No infieras una postura moral a partir de acciones descritas. Cada ID es independiente.
Devuelve exclusivamente un objeto JSON con todos los ID como claves y valores booleanos true o false (no cadenas), sin campos adicionales, sin explicaciones ni omisiones.
MENSAJES:
"""
END = "\nFin. Devuelve todos los ID exactamente una vez, en un solo objeto JSON."
EXPECTED_SERVICE = {
    "OLLAMA_CONTEXT_LENGTH": "16384", "OLLAMA_KV_CACHE_TYPE": "q4_0",
    "OLLAMA_NUM_PARALLEL": "1", "OLLAMA_MAX_LOADED_MODELS": "1",
    "OLLAMA_KEEP_ALIVE": "5m", "OLLAMA_HOST": "127.0.0.1:11434",
    "OLLAMA_NO_CLOUD": "1",
}


def estimate(text):
    # Conservative packing heuristic, not a model tokenizer.
    lex = len(re.findall(r"[a-zA-Z]+|[0-9]|[^\w \t]", text))
    return max(lex, math.ceil(len(text.encode("utf-8")) / 3.5))


def make_task(case, seed):
    rng = random.Random(seed + case["variant"])
    pool = [(s, True) for s in POSITIVE] + [(s, False) for s in NEGATIVE]
    lines, labels = [], {}
    n = 0
    while n < 360:
        if n % len(pool) == 0:
            rng.shuffle(pool)
        base, label = pool[n % len(pool)]
        msg = rng.choice(LEAD) + base + rng.choice(TAIL)
        key = f"M{n+1:04d}"
        line = f"{key} | {rng.choice(('Ana','Luis','Javier','Lucía'))}: {msg}\n"
        if estimate(INTRO + "".join(lines) + line + END) > case["target"]:
            break
        lines.append(line)
        labels[key] = label
        n += 1
    prompt = INTRO + "".join(lines) + END
    if not labels or len(set(labels.values())) != 2:
        raise ValueError("Corpus insufficient or unbalanced")
    return prompt, labels, {
        "estimated_input": estimate(prompt),
        "prompt_sha256": hashlib.sha256(prompt.encode()).hexdigest(),
    }


def plan():
    return [dict(phase="B", context=CONTEXT, occupancy=pct,
                 target=int(CONTEXT*pct/100), output=OUTPUT, think=False,
                 variant=3900+i, kind="single", minutes=0, gpu_layers=None)
            for i, pct in enumerate(p for p in OCCUPANCIES for _ in range(3))]


class Pairs(list):
    pass


def grade(answer, expected):
    try:
        pairs = json.loads(answer, object_pairs_hook=Pairs)
        valid_json = isinstance(pairs, Pairs)
    except (ValueError, TypeError):
        pairs, valid_json = [], False
    actual, duplicates = {}, set()
    if valid_json:
        for key, value in pairs:
            if key in actual:
                duplicates.add(key)
            actual[key] = value
    missing = set(expected) - set(actual)
    extra = set(actual) - set(expected)
    invalid = {k for k in expected if k in actual and type(actual[k]) is not bool}
    usable = set(expected) - missing - invalid - duplicates
    tp = sum(expected[k] and actual[k] for k in usable)
    tn = sum(not expected[k] and not actual[k] for k in usable)
    fp = sum(not expected[k] and actual[k] for k in usable)
    fn = sum(expected[k] and not actual[k] for k in usable)
    positives = sum(expected.values())
    precision = tp / (tp+fp) if tp+fp else None
    recall = tp / positives if positives else None
    accuracy = (tp+tn) / len(expected)
    schema = valid_json and not (missing or extra or invalid or duplicates)
    return dict(valid_json_object=valid_json, schema_complete=schema,
                messages=len(expected), positives=positives, correct=tp+tn,
                tp=tp, tn=tn, fp=fp, fn_answered=fn, unevaluated=len(expected)-len(usable),
                false_positive_ids=sorted(k for k in usable if not expected[k] and actual[k]),
                false_negative_ids=sorted(k for k in usable if expected[k] and not actual[k]),
                missing=sorted(missing), extra=sorted(extra), invalid=sorted(invalid),
                duplicates=sorted(duplicates), precision=precision, recall=recall,
                accuracy=accuracy, perfect=bool(schema and tp+tn == len(expected)))


def self_test():
    from collections import Counter
    cases = plan()
    assert len(cases) == 9
    for case in cases:
        prompt, gold, meta = make_task(case, SEED)
        assert meta["estimated_input"] <= case["target"]
        assert case["target"] + OUTPUT < CONTEXT
        assert make_task(case, SEED)[0] == prompt
        assert all(prompt.count(k + " |") == 1 for k in gold)
        assert grade(json.dumps(gold), gold)["perfect"]
        print(f'{case["occupancy"]}% · ~{meta["estimated_input"]} input · '
              f'{len(gold)} messages · {dict(Counter(gold.values()))}')
    gold = {"M0001": True, "M0002": False}
    assert grade('{"M0001":true,"M0001":true,"M0002":false}', gold)["duplicates"]
    assert grade('{"M0001":1,"M0002":false}', gold)["invalid"]
    assert grade('{"M0001":false}', gold)["accuracy"] == 0
    assert grade('{"M0001":true,"M0002":false,"extra":false}', gold)["schema_complete"] is False
    assert grade('["not an object"]', gold)["valid_json_object"] is False
    assert grade('broken', gold)["valid_json_object"] is False
    assert grade('{"M0001":false,"M0002":true}', gold)["accuracy"] == 0
    print("C39 self-tests passed (corpus, determinism, output scoring).")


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
        raise RuntimeError("Ollama configured environment differs from C39 defaults")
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
            or cfg.seed != SEED or 16384 not in cfg.contexts or 4096 not in cfg.outputs):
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
        if False not in meta["ollama"]["modes"] or meta["ollama"]["limit"] < CONTEXT:
            raise RuntimeError("Required context or thinking control unavailable")
        notes = [
            "Classification experiment: 9 synthetic Spanish batches, three per target occupancy.",
            "Target tokens estimated; use measured prompt counts; all IDs scored individually.",
            "Synthetic corpus reuses 72 authored patterns with randomized neutral lead-ins/suffixes and order; not independent real-world chat evidence.",
            "Standard report score is a coarse 0–5 display. See classification.json and classification.csv for exact results.",
            "Warm repeated requests after first cold load; all quality errors recorded, only verified safe terminal responses may continue.",
        ]
        cid = db.create("full", asdict(cfg), meta, cases, notes)
        print(f"Campaign {cid}", flush=True)
        evidence = Path("thermal-test") / f"classification-campaign-{cid}"
        evidence.mkdir(parents=True, exist_ok=False)
        shutil.copy2(Path(__file__).resolve(), evidence/"run_campaign39_classification.py")
        shutil.copy2("configs/benchmark-c19.toml", evidence/"benchmark-c19.toml")
        (evidence/"initial-configuration.json").write_text(json.dumps(initial, indent=2))
        corpus = []
        for case in cases:
            prompt, labels, info = make_task(case, cfg.seed)
            corpus.append(dict(case=case, prompt=prompt, expected=labels, **info))
        (evidence/"corpus.json").write_text(json.dumps(corpus, ensure_ascii=False, indent=2))
        records = []

        def eval_classification(case, stats, expected):
            # Score independently, then invoke native integrity checks without replacing
            # or suppressing their resource/context/truncation gates.
            result = grade(stats.get("answer",""), expected)
            result.update(variant=case["variant"], target_occupancy=case["occupancy"],
                          measured_prompt_tokens=stats.get("prompt_eval_count"),
                          generated_tokens=stats.get("eval_count"), elapsed_s=stats.get("elapsed_s"),
                          placement=stats.get("placement"), done_reason=stats.get("done_reason"),
                          integrity_verified=False)
            records.append(result)
            (evidence/"classification.json").write_text(json.dumps(records, indent=2))
            try:
                original_evaluate(case, stats, {})
            finally:
                stats["correct"] = result["perfect"]
                stats["score"] = 5 if result["perfect"] else min(4, int(5*result["accuracy"]))
                stats["classification"] = result
            if stats.get("loaded") is not True or stats.get("placement") != "gpu":
                raise RuntimeError("Verified full GPU placement required")
            tokens, generated = stats.get("prompt_eval_count"), stats.get("eval_count")
            if (stats.get("http_status") != 200 or stats.get("done_reason") != "stop"
                    or stats.get("client_still_active") or not isinstance(tokens,int)
                    or not isinstance(generated,int) or not 0 < generated < OUTPUT):
                raise RuntimeError("Incomplete or nonterminal response; stopping instead of continuing")
            result["integrity_verified"] = True
            (evidence/"classification.json").write_text(json.dumps(records, indent=2))
            if not result["perfect"]:
                raise QualityFailure("classification mismatch or malformed JSON")

        runner.task, runner.evaluate = make_task, eval_classification
        engine = runner.Runner(cfg, db, cid, meta)
        state, reason, failures = "completed", None, 0
        db.state(cid, "running")
        try:
            engine.monitor.start()
            for step, case in enumerate(cases):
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
                    print("Recorded classification quality failure; continuing safe workload.", flush=True)
            engine.release()
            engine.monitor.check()
            if failures:
                reason = f"Classification completed with {failures} non-perfect batches; see exact scoring."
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
            with (evidence/"classification.csv").open("w",newline="") as f:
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
