// Runs the shared JSON test vectors (shared/test_vectors) against the Dart
// engines. The backend runs the same vectors against its Python ports
// (backend/tests/test_governance.py), so a change to either engine that is not
// mirrored in the other fails one of the two suites.

import 'dart:convert';
import 'dart:io';

import 'package:cardioconnect/domain/inr_engine.dart';
import 'package:cardioconnect/domain/models.dart';
import 'package:cardioconnect/domain/symptom_engine.dart';
import 'package:flutter_test/flutter_test.dart';

Map<String, Object?> _load(String name) =>
    jsonDecode(File('shared/test_vectors/$name').readAsStringSync()) as Map<String, Object?>;

double? _d(Object? v) => (v as num?)?.toDouble();

InrPlan? _plan(Object? raw) {
  if (raw == null) return null;
  final m = Map<String, Object?>.from(raw as Map);
  final approval = DateTime.parse(m['approval_date'] as String);
  return InrPlan(
    id: 1,
    patientId: 1,
    anticoagulant: m['anticoagulant'] as String,
    targetInr: _d(m['target'])!,
    lowerLimit: _d(m['lower'])!,
    upperLimit: _d(m['upper'])!,
    criticalLow: _d(m['critical_low']),
    criticalHigh: _d(m['critical_high']),
    repeatTestingInstructions: m['repeat_instructions'] as String,
    guidelineReference: m['guideline_ref'] as String,
    protocolVersion: m['protocol_version'] as String,
    approvedBy: m['approved_by'] as String,
    approvalDate: approval,
    effectiveFrom: approval,
    isActive: m['is_active'] as bool,
  );
}

void main() {
  const engine = InrEngine();
  final inr = _load('inr_cases.json');

  group('INR vectors: evaluate', () {
    for (final raw in inr['evaluate'] as List) {
      final c = Map<String, Object?>.from(raw as Map);
      test(c['name'] as String, () {
        final e = engine.evaluate(_d(c['value'])!, _plan(c['plan']));
        expect(e.classification.name, c['classification']);
        expect(e.alert.name, c['alert']);
        expect(e.messageKeys, List<String>.from(c['message_keys'] as List));
      });
    }
  });

  group('INR vectors: entry', () {
    final now = DateTime(2026, 12, 1);
    for (final raw in inr['entry'] as List) {
      final c = Map<String, Object?>.from(raw as Map);
      test(c['name'] as String, () {
        final r = engine.checkEntry(raw: c['raw'] as String, sampleDate: now, now: now, existing: const []);
        expect(r.value, _d(c['value']));
        expect(r.error?.name, c['error']);
        expect(r.needsConfirmation, c['needs_confirmation']);
      });
    }
  });

  group('Symptom vectors', () {
    const sym = SymptomEngine();
    for (final raw in _load('symptom_cases.json')['cases'] as List) {
      final c = Map<String, Object?>.from(raw as Map);
      test(c['name'] as String, () {
        final answers = <SymptomId, SymptomAnswer>{
          for (final e in Map<String, Object?>.from(c['answers'] as Map).entries)
            SymptomId.values.byName(e.key): SymptomAnswer(
              present: (e.value as Map)['present'] as bool,
              followUp: (e.value as Map)['followUp'] as bool,
            ),
        };
        final a = sym.assess(answers);
        expect(a.level.name, c['level']);
        expect(a.rules.map((r) => r.id).toList(), List<String>.from(c['rules'] as List));
      });
    }
  });
}
