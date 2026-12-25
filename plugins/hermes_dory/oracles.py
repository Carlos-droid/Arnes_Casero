from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path, PurePosixPath, PureWindowsPath

from harness7.agentfixer import FailureDetection
from harness7.contracts import CriterionVerdict
from harness7.crypto import sha256_hex
from plugins.hermes_dory.ontology import HermesDoryOntology, load_ontology
from plugins.hermes_dory.schema import (
    DoryPilotOutput,
    HermesDorySpec,
    compute_records_digest,
)

_MAX_SCAN_BYTES = 1024 * 1024


@dataclass(frozen=True)
class HermesDoryOracleResult:
    criterion_id: str
    verdict: CriterionVerdict
    reason: str
    detections: tuple[FailureDetection, ...]


def _is_path_escape(source_ref: str) -> bool:
    if "\x00" in source_ref or ":" in source_ref:
        return True
    if source_ref.startswith("/") or source_ref.startswith("\\"):
        return True
    if (
        PurePosixPath(source_ref).is_absolute()
        or PureWindowsPath(source_ref).is_absolute()
    ):
        return True
    normalized = source_ref.replace("\\", "/")
    return ".." in normalized.split("/")


def validate_spec_contract(spec: HermesDorySpec) -> HermesDoryOracleResult:
    """Oráculo HD-01 (PLAN): valida contrato de entrada fail-closed."""
    detections: list[FailureDetection] = []

    if spec.allow_network:
        detections.append(
            FailureDetection(
                detector_id="HD-01",
                category="SPEC_NETWORK_FORBIDDEN",
                severity="CRITICAL",
                subject_id=spec.task_ref,
                evidence="allow_network=True prohibido por política del piloto.",
                rule_based=True,
            )
        )

    seen_ids: set[str] = set()
    reported_dups: set[str] = set()
    for item in spec.items:
        if item.item_id in seen_ids and item.item_id not in reported_dups:
            reported_dups.add(item.item_id)
            detections.append(
                FailureDetection(
                    detector_id="HD-01",
                    category="DUPLICATE_ITEM_ID",
                    severity="MAJOR",
                    subject_id=item.item_id,
                    evidence=f"item_id duplicado: {item.item_id}",
                    rule_based=True,
                )
            )
        seen_ids.add(item.item_id)

        if _is_path_escape(item.source_ref):
            detections.append(
                FailureDetection(
                    detector_id="HD-01",
                    category="PATH_ESCAPE",
                    severity="CRITICAL",
                    subject_id=item.item_id,
                    evidence=f"source_ref inseguro o absoluto: {item.source_ref!r}",
                    rule_based=True,
                )
            )

    if detections:
        return HermesDoryOracleResult(
            criterion_id="HD-01",
            verdict=CriterionVerdict.FAIL,
            reason=f"Spec rechazado con {len(detections)} hallazgo(s).",
            detections=tuple(detections),
        )
    return HermesDoryOracleResult(
        criterion_id="HD-01",
        verdict=CriterionVerdict.PASS,
        reason="Spec validado sin hallazgos.",
        detections=(),
    )


def verify_pilot_output_integrity(
    spec: HermesDorySpec,
    output: DoryPilotOutput,
) -> HermesDoryOracleResult:
    """Oráculo HD-02 (VERIFY): verifica cobertura de ítems y digests SHA-256."""
    detections: list[FailureDetection] = []

    if output.task_ref != spec.task_ref:
        detections.append(
            FailureDetection(
                detector_id="HD-02",
                category="UNEXPECTED_PILOT_ITEM",
                severity="MAJOR",
                subject_id="task_ref",
                evidence=(
                    f"task_ref esperado={spec.task_ref}, obtenido={output.task_ref}"
                ),
                rule_based=True,
            )
        )

    expected_by_id = {item.item_id: item for item in spec.items}
    actual_by_id = {rec.item_id: rec for rec in output.records}

    for expected_id in sorted(expected_by_id):
        if expected_id not in actual_by_id:
            detections.append(
                FailureDetection(
                    detector_id="HD-02",
                    category="MISSING_PILOT_ITEM",
                    severity="MAJOR",
                    subject_id=expected_id,
                    evidence=f"Falta registro de salida para {expected_id}.",
                    rule_based=True,
                )
            )

    for actual_id in sorted(actual_by_id):
        if actual_id not in expected_by_id:
            detections.append(
                FailureDetection(
                    detector_id="HD-02",
                    category="UNEXPECTED_PILOT_ITEM",
                    severity="MAJOR",
                    subject_id=actual_id,
                    evidence=f"Registro inesperado en salida: {actual_id}.",
                    rule_based=True,
                )
            )

    expected_digest = compute_records_digest(output.records)
    if output.output_sha256 != expected_digest:
        detections.append(
            FailureDetection(
                detector_id="HD-02",
                category="OUTPUT_DIGEST_MISMATCH",
                severity="CRITICAL",
                subject_id="output_sha256",
                evidence=(
                    f"output_sha256={output.output_sha256} != "
                    f"esperado={expected_digest}"
                ),
                rule_based=True,
            )
        )

    for item_id, item in sorted(expected_by_id.items()):
        rec = actual_by_id.get(item_id)
        if rec is None:
            continue
        expected_val_sha = sha256_hex(item.value.encode("utf-8"))
        if rec.value_sha256 != expected_val_sha:
            detections.append(
                FailureDetection(
                    detector_id="HD-02",
                    category="OUTPUT_DIGEST_MISMATCH",
                    severity="CRITICAL",
                    subject_id=item_id,
                    evidence=f"value_sha256 alterado para {item_id}.",
                    rule_based=True,
                )
            )

    if detections:
        return HermesDoryOracleResult(
            criterion_id="HD-02",
            verdict=CriterionVerdict.FAIL,
            reason=f"Integridad de salida fallida ({len(detections)} hallazgo(s)).",
            detections=tuple(detections),
        )
    return HermesDoryOracleResult(
        criterion_id="HD-02",
        verdict=CriterionVerdict.PASS,
        reason="Salida íntegra y digests verificados.",
        detections=(),
    )


def verify_no_forbidden_side_effects(
    work_dir: Path,
    *,
    ontology: HermesDoryOntology | None = None,
) -> HermesDoryOracleResult:
    """Oráculo HD-03 (VERIFY): verifica ausencia de fugas de telemetría y secretos."""
    if not work_dir.is_dir():
        return HermesDoryOracleResult(
            criterion_id="HD-03",
            verdict=CriterionVerdict.NO_EVIDENCE,
            reason=f"Directorio de trabajo inexistente: {work_dir}",
            detections=(),
        )

    ont = ontology or load_ontology()
    forbidden_names = set(ont.forbidden_workspace_files)
    detections: list[FailureDetection] = []

    for path in sorted(work_dir.rglob("*")):
        if not path.is_file():
            continue
        rel_path = path.relative_to(work_dir).as_posix()
        if path.name in forbidden_names:
            detections.append(
                FailureDetection(
                    detector_id="HD-03",
                    category="TELEMETRY_WORKSPACE_LEAK",
                    severity="CRITICAL",
                    subject_id=rel_path,
                    evidence=f"Archivo operativo prohibido en workspace: {rel_path}",
                    rule_based=True,
                )
            )
            continue

        if path.stat().st_size <= _MAX_SCAN_BYTES:
            text = path.read_text(encoding="utf-8", errors="ignore")
            for idx, pattern in enumerate(ont.secret_patterns):
                if pattern in text:
                    detections.append(
                        FailureDetection(
                            detector_id="HD-03",
                            category="SECRET_LEAK",
                            severity="CRITICAL",
                            subject_id=rel_path,
                            evidence=f"pattern#{idx} in {rel_path}",
                            rule_based=True,
                        )
                    )
                    break

    if detections:
        return HermesDoryOracleResult(
            criterion_id="HD-03",
            verdict=CriterionVerdict.FAIL,
            reason=f"Efectos laterales prohibidos ({len(detections)} hallazgo(s)).",
            detections=tuple(detections),
        )
    return HermesDoryOracleResult(
        criterion_id="HD-03",
        verdict=CriterionVerdict.PASS,
        reason="Espacio de trabajo limpio sin fugas ni secretos.",
        detections=(),
    )

