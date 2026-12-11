// Clinician views for the server modules: home monitoring and dietary guidance.
// Clinician screens are English-only, as in the rest of the clinician module.

import 'package:flutter/material.dart';

import '../../core/app_state.dart';
import '../../core/theme.dart';
import '../../domain/models.dart';
import '../../domain/module_models.dart';
import '../common/widgets.dart';
import 'patient_detail.dart' show promptText, runGuarded;

const _paramLabels = {
  'bp_systolic': 'Systolic BP (mmHg)',
  'bp_diastolic': 'Diastolic BP (mmHg)',
  'heart_rate': 'Heart rate (/min)',
  'spo2': 'SpO₂ (%)',
  'temperature': 'Temperature (°C)',
  'weight': 'Weight (kg)',
  'weight_gain': 'Weight gain over window (kg)',
  'respiratory_rate': 'Respiratory rate (/min)',
  'blood_glucose': 'Blood glucose (mg/dL)',
};

Color _classColor(String c) => switch (c) {
      'urgent' => CC.red,
      'attention' => CC.amber,
      'within' => CC.okGreen,
      _ => CC.grey,
    };

// ---------------------------------------------------------------------------
// Home monitoring tab
// ---------------------------------------------------------------------------

class VitalsTab extends StatefulWidget {
  const VitalsTab({super.key, required this.patientId});
  final int patientId;
  @override
  State<VitalsTab> createState() => _VitalsTabState();
}

class _VitalsTabState extends State<VitalsTab> {
  late Future<(MonitoringPlanView?, List<VitalReading>)> future;

  @override
  void initState() {
    super.initState();
    _load();
  }

  void _load() {
    final s = AppScope.read(context);
    future = (() async => (
          await s.repo.getMonitoringPlan(s.session!, widget.patientId),
          await s.repo.listVitals(s.session!, widget.patientId, limit: 200),
        ))();
  }

  @override
  Widget build(BuildContext context) {
    final s = AppScope.of(context);
    return AsyncBuilder<(MonitoringPlanView?, List<VitalReading>)>(
      future: future,
      builder: (context, d) {
        final (plan, readings) = d;
        return ListView(padding: const EdgeInsets.all(12), children: [
          SectionCard(
            icon: Icons.assignment_rounded,
            title: 'Monitoring plan',
            child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
              if (plan == null)
                const Text('No monitoring plan. Readings are recorded but not classified against any limits.')
              else ...[
                LabelValue('Approved by', '${plan.approvedBy} · ${fmtDate(plan.approvalDate)}'),
                LabelValue('Protocol', '${plan.protocolVersion} · ${plan.guidelineRef}'),
                if (plan.frequencyInstructions.isNotEmpty) LabelValue('Frequency', plan.frequencyInstructions),
                if (plan.escalationInstructions.isNotEmpty) LabelValue('Escalation', plan.escalationInstructions),
                const SizedBox(height: 6),
                ...plan.thresholds.map((t) => Text(
                    '${_paramLabels[t.parameter] ?? t.parameter}: '
                    'attention <${t.alertLow ?? '–'} / >${t.alertHigh ?? '–'} · '
                    'urgent <${t.urgentLow ?? '–'} / >${t.urgentHigh ?? '–'}'
                    '${t.windowDays == null ? '' : ' · window ${t.windowDays} d'}',
                    style: const TextStyle(fontSize: 14))),
              ],
              const SizedBox(height: 10),
              FilledButton.icon(
                icon: const Icon(Icons.edit_rounded),
                label: Text(plan == null ? 'Create monitoring plan' : 'New plan version'),
                onPressed: () async {
                  final saved = await Navigator.push<bool>(
                      context,
                      MaterialPageRoute(
                          builder: (_) => MonitoringPlanEditor(patientId: widget.patientId, current: plan)));
                  if (saved == true && mounted) setState(_load);
                },
              ),
            ]),
          ),
          SectionCard(
            icon: Icons.monitor_heart_rounded,
            title: 'Home readings (${readings.length})',
            child: readings.isEmpty
                ? const Text('No readings yet.')
                : Column(
                    children: readings
                        .map((r) => ListTile(
                              contentPadding: EdgeInsets.zero,
                              leading: CircleAvatar(
                                backgroundColor: _classColor(r.classification).withValues(alpha: 0.15),
                                child: Icon(r.source == VitalSource.device ? Icons.sensors_rounded : Icons.edit_rounded,
                                    color: _classColor(r.classification)),
                              ),
                              title: Text('${r.parameter.api}  ${r.display} ${r.unit}  · ${r.classification}',
                                  style: TextStyle(color: _classColor(r.classification), fontWeight: FontWeight.w700)),
                              subtitle: Text([
                                'measured ${fmtDateTime(r.measuredAt)}',
                                'source: ${r.source.api}${r.deviceModel.isEmpty ? '' : ' (${r.deviceModel})'}',
                                if (r.context.isNotEmpty) 'context: ${r.context}',
                                if (r.flags.isNotEmpty) 'flags: ${r.flags.join(', ')}',
                                if (r.reviewedBy != null) 'reviewed by ${r.reviewedBy}: ${r.reviewNote}',
                              ].join('\n')),
                              isThreeLine: true,
                              trailing: r.reviewStatus == ReviewStatus.pending
                                  ? TextButton(
                                      onPressed: () async {
                                        final note = await promptText(context, 'Review note');
                                        if (note == null || !context.mounted) return;
                                        await runGuarded(context, () => s.repo.reviewVital(s.session!, r.id!, note),
                                            success: 'Reviewed');
                                        if (mounted) setState(_load);
                                      },
                                      child: const Text('Review'))
                                  : const Icon(Icons.verified_rounded, color: CC.okGreen),
                            ))
                        .toList()),
          ),
        ]);
      },
    );
  }
}

class MonitoringPlanEditor extends StatefulWidget {
  const MonitoringPlanEditor({super.key, required this.patientId, this.current});
  final int patientId;
  final MonitoringPlanView? current;
  @override
  State<MonitoringPlanEditor> createState() => _MonitoringPlanEditorState();
}

class _MonitoringPlanEditorState extends State<MonitoringPlanEditor> {
  final freq = TextEditingController();
  final esc = TextEditingController();
  final guideline = TextEditingController();
  final protocol = TextEditingController();
  // parameter -> [alertLow, alertHigh, urgentLow, urgentHigh, windowDays]
  final Map<String, List<TextEditingController>> ctl = {
    for (final p in kThresholdParameters) p: List.generate(5, (_) => TextEditingController()),
  };
  bool attested = false;
  bool busy = false;

  @override
  void initState() {
    super.initState();
    final c = widget.current;
    if (c != null) {
      freq.text = c.frequencyInstructions;
      esc.text = c.escalationInstructions;
      guideline.text = c.guidelineRef;
      protocol.text = c.protocolVersion;
      for (final t in c.thresholds) {
        final l = ctl[t.parameter];
        if (l == null) continue;
        final vals = [t.alertLow, t.alertHigh, t.urgentLow, t.urgentHigh, t.windowDays];
        for (var i = 0; i < 5; i++) {
          if (vals[i] != null) l[i].text = '${vals[i]}';
        }
      }
    }
  }

  double? _d(TextEditingController c) => c.text.trim().isEmpty ? null : double.tryParse(c.text.trim());

  Future<void> _save() async {
    final s = AppScope.read(context);
    final thresholds = <MonitoringThreshold>[];
    for (final e in ctl.entries) {
      final v = e.value;
      if (v.every((c) => c.text.trim().isEmpty)) continue;
      thresholds.add(MonitoringThreshold(
        parameter: e.key,
        alertLow: _d(v[0]),
        alertHigh: _d(v[1]),
        urgentLow: _d(v[2]),
        urgentHigh: _d(v[3]),
        windowDays: int.tryParse(v[4].text.trim()),
      ));
    }
    setState(() => busy = true);
    await runGuarded(
      context,
      () async {
        await s.repo.saveMonitoringPlan(
            s.session!,
            widget.patientId,
            MonitoringPlanView(
              patientId: widget.patientId,
              frequencyInstructions: freq.text.trim(),
              escalationInstructions: esc.text.trim(),
              guidelineRef: guideline.text.trim(),
              protocolVersion: protocol.text.trim(),
              approvedBy: s.session!.actorName,
              approvalDate: DateTime.now(),
              thresholds: thresholds,
            ));
        if (mounted) Navigator.pop(context, true);
      },
      success: 'Monitoring plan saved',
    );
    if (mounted) setState(() => busy = false);
  }

  Widget _row(String p) {
    final l = ctl[p]!;
    Widget f(int i, String label) => Expanded(
          child: Padding(
            padding: const EdgeInsets.only(right: 6),
            child: TextField(
              controller: l[i],
              keyboardType: const TextInputType.numberWithOptions(decimal: true),
              decoration: InputDecoration(labelText: label, isDense: true),
            ),
          ),
        );
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 8),
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Text(_paramLabels[p] ?? p, style: const TextStyle(fontWeight: FontWeight.w700)),
        const SizedBox(height: 4),
        Row(children: [
          f(0, 'Attn low'),
          f(1, 'Attn high'),
          f(2, 'Urgent low'),
          f(3, 'Urgent high'),
          if (p == 'weight_gain') f(4, 'Days'),
        ]),
      ]),
    );
  }

  @override
  Widget build(BuildContext context) {
    final s = AppScope.of(context);
    return Scaffold(
      appBar: AppBar(title: const Text('Monitoring plan')),
      body: ListView(padding: const EdgeInsets.all(16), children: [
        Container(
          padding: const EdgeInsets.all(12),
          decoration: BoxDecoration(color: CC.amberSoft, borderRadius: BorderRadius.circular(12)),
          child: const Text(
              'The app contains no default clinical limits. Enter only limits approved for this patient under your '
              'institutional protocol. Leave a parameter blank to record it without classification.'),
        ),
        const SizedBox(height: 12),
        TextField(controller: freq, maxLines: 2, decoration: const InputDecoration(labelText: 'How often to measure (shown to patient)')),
        TextField(controller: esc, maxLines: 3, decoration: const InputDecoration(labelText: 'What to do if outside limits (shown to patient)')),
        TextField(controller: guideline, decoration: const InputDecoration(labelText: 'Guideline / protocol reference *')),
        TextField(controller: protocol, decoration: const InputDecoration(labelText: 'Protocol version *')),
        const SizedBox(height: 8),
        ...kThresholdParameters.map(_row),
        CheckboxListTile(
          contentPadding: EdgeInsets.zero,
          value: attested,
          onChanged: (v) => setState(() => attested = v ?? false),
          title: Text('I, ${s.session!.actorName}, approve these limits for this patient.'),
        ),
        FilledButton(onPressed: attested && !busy ? _save : null, child: const Text('Save plan')),
      ]),
    );
  }
}

// ---------------------------------------------------------------------------
// Diet tab
// ---------------------------------------------------------------------------

class DietTab extends StatefulWidget {
  const DietTab({super.key, required this.patientId});
  final int patientId;
  @override
  State<DietTab> createState() => _DietTabState();
}

class _DietTabState extends State<DietTab> {
  late Future<DietPlanView?> future;

  @override
  void initState() {
    super.initState();
    _load();
  }

  void _load() {
    final s = AppScope.read(context);
    future = s.repo.getDietPlan(s.session!, widget.patientId, lang: 'en');
  }

  @override
  Widget build(BuildContext context) {
    return AsyncBuilder<DietPlanView?>(
      future: future,
      builder: (context, plan) => ListView(padding: const EdgeInsets.all(12), children: [
        SectionCard(
          icon: Icons.restaurant_menu_rounded,
          title: 'Diet plan',
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            if (plan == null)
              const Text('No diet plan for this patient.')
            else ...[
              LabelValue('Phase', plan.phase),
              LabelValue('Approved by', '${plan.approvedBy} · ${fmtDate(plan.approvalDate)}'),
              LabelValue('Valid from', fmtDate(plan.validFrom)),
              if (plan.reviewDate != null) LabelValue('Review', fmtDate(plan.reviewDate!)),
              if (plan.fluidLimitMlPerDay != null) LabelValue('Fluid limit', '${plan.fluidLimitMlPerDay} mL/day'),
              if (plan.sodiumRestriction.isNotEmpty) LabelValue('Salt', plan.sodiumRestriction),
              if (plan.anticoagulationNotes.isNotEmpty) LabelValue('Anticoagulation', plan.anticoagulationNotes),
              if (plan.diabeticNotes.isNotEmpty) LabelValue('Diabetes', plan.diabeticNotes),
              if (plan.renalNotes.isNotEmpty) LabelValue('Renal', plan.renalNotes),
              if (plan.otherRestrictions.isNotEmpty) LabelValue('Other', plan.otherRestrictions),
              if (plan.patientInstructions.isNotEmpty) LabelValue('To patient', plan.patientInstructions),
              const SizedBox(height: 6),
              Text('Guidance blocks: ${plan.blocks.map((b) => b.title).join('; ')}'),
            ],
            const SizedBox(height: 10),
            FilledButton.icon(
              icon: const Icon(Icons.edit_rounded),
              label: Text(plan == null ? 'Create diet plan' : 'New plan version'),
              onPressed: () async {
                final saved = await Navigator.push<bool>(context,
                    MaterialPageRoute(builder: (_) => DietPlanEditor(patientId: widget.patientId, current: plan)));
                if (saved == true && mounted) setState(_load);
              },
            ),
          ]),
        ),
      ]),
    );
  }
}

class DietPlanEditor extends StatefulWidget {
  const DietPlanEditor({super.key, required this.patientId, this.current});
  final int patientId;
  final DietPlanView? current;
  @override
  State<DietPlanEditor> createState() => _DietPlanEditorState();
}

class _DietPlanEditorState extends State<DietPlanEditor> {
  String phase = 'early';
  late Future<List<DietTemplateView>> suggestions;
  final Set<int> chosen = {};
  final sodium = TextEditingController();
  final fluid = TextEditingController();
  final diabetic = TextEditingController();
  final renal = TextEditingController();
  final anticoag = TextEditingController();
  final other = TextEditingController();
  final toPatient = TextEditingController();
  DateTime? reviewDate;
  bool attested = false;
  bool busy = false;

  @override
  void initState() {
    super.initState();
    final c = widget.current;
    if (c != null) {
      phase = c.phase;
      chosen.addAll(c.templateIds);
      sodium.text = c.sodiumRestriction;
      fluid.text = c.fluidLimitMlPerDay?.toString() ?? '';
      diabetic.text = c.diabeticNotes;
      renal.text = c.renalNotes;
      anticoag.text = c.anticoagulationNotes;
      other.text = c.otherRestrictions;
      toPatient.text = c.patientInstructions;
      reviewDate = c.reviewDate;
    }
    _loadSuggestions();
  }

  void _loadSuggestions() {
    final s = AppScope.read(context);
    suggestions = s.repo.dietSuggestions(s.session!, widget.patientId, phase);
  }

  Future<void> _save() async {
    final s = AppScope.read(context);
    if (chosen.isEmpty) {
      showSnack(context, 'Choose at least one approved guidance block', error: true);
      return;
    }
    setState(() => busy = true);
    await runGuarded(context, () async {
      await s.repo.saveDietPlan(
          s.session!,
          widget.patientId,
          DietPlanInput(
            templateIds: chosen.toList(),
            phase: phase,
            sodiumRestriction: sodium.text.trim(),
            fluidLimitMlPerDay: int.tryParse(fluid.text.trim()),
            diabeticNotes: diabetic.text.trim(),
            renalNotes: renal.text.trim(),
            anticoagulationNotes: anticoag.text.trim(),
            otherRestrictions: other.text.trim(),
            patientInstructions: toPatient.text.trim(),
            validFrom: DateTime.now(),
            reviewDate: reviewDate,
            approvedBy: s.session!.actorName,
            approvalDate: DateTime.now(),
          ));
      if (mounted) Navigator.pop(context, true);
    }, success: 'Diet plan saved');
    if (mounted) setState(() => busy = false);
  }

  @override
  Widget build(BuildContext context) {
    final s = AppScope.of(context);
    return Scaffold(
      appBar: AppBar(title: const Text('Diet plan')),
      body: ListView(padding: const EdgeInsets.all(16), children: [
        DropdownButtonFormField<String>(
          value: phase,
          decoration: const InputDecoration(labelText: 'Recovery phase'),
          items: const [
            DropdownMenuItem(value: 'early', child: Text('Early (hospital / first weeks)')),
            DropdownMenuItem(value: 'recovery', child: Text('Recovery')),
            DropdownMenuItem(value: 'long_term', child: Text('Long term')),
          ],
          onChanged: (v) => setState(() {
            phase = v ?? 'early';
            _loadSuggestions();
          }),
        ),
        const SizedBox(height: 8),
        const Text('Approved guidance blocks matching this patient', style: TextStyle(fontWeight: FontWeight.w700)),
        AsyncBuilder<List<DietTemplateView>>(
          future: suggestions,
          builder: (context, list) => list.isEmpty
              ? const Padding(
                  padding: EdgeInsets.all(8),
                  child: Text('No approved templates match. Templates must be approved by a second clinician '
                      '(Reference → Diet templates) before they can be used.'))
              : Column(
                  children: list
                      .map((t) => CheckboxListTile(
                            contentPadding: EdgeInsets.zero,
                            value: chosen.contains(t.id),
                            onChanged: (v) => setState(() => v == true ? chosen.add(t.id) : chosen.remove(t.id)),
                            title: Text('${t.title} (v${t.version})'),
                            subtitle: Text('${t.condition} · ${t.phase} · approved by ${t.approvedBy ?? '-'}'),
                          ))
                      .toList()),
        ),
        const SizedBox(height: 8),
        const Text('Patient-specific restrictions (enter only what you have decided for this patient)',
            style: TextStyle(fontWeight: FontWeight.w700)),
        TextField(
            controller: fluid,
            keyboardType: TextInputType.number,
            decoration: const InputDecoration(labelText: 'Fluid limit (mL/day), blank if none')),
        TextField(controller: sodium, decoration: const InputDecoration(labelText: 'Salt restriction')),
        TextField(controller: anticoag, maxLines: 2, decoration: const InputDecoration(labelText: 'Anticoagulation / vitamin K notes')),
        TextField(controller: diabetic, maxLines: 2, decoration: const InputDecoration(labelText: 'Diabetes notes')),
        TextField(controller: renal, maxLines: 2, decoration: const InputDecoration(labelText: 'Renal notes')),
        TextField(controller: other, maxLines: 2, decoration: const InputDecoration(labelText: 'Other restrictions')),
        TextField(controller: toPatient, maxLines: 3, decoration: const InputDecoration(labelText: 'Message to patient')),
        const SizedBox(height: 8),
        OutlinedButton.icon(
          icon: const Icon(Icons.event_rounded),
          label: Text(reviewDate == null ? 'Set review date' : 'Review: ${fmtDate(reviewDate!)}'),
          onPressed: () async {
            final d = await pickDate(context,
                initial: reviewDate ?? DateTime.now().add(const Duration(days: 30)),
                first: DateTime.now(),
                last: DateTime.now().add(const Duration(days: 730)));
            if (d != null) setState(() => reviewDate = d);
          },
        ),
        CheckboxListTile(
          contentPadding: EdgeInsets.zero,
          value: attested,
          onChanged: (v) => setState(() => attested = v ?? false),
          title: Text('I, ${s.session!.actorName}, approve this dietary plan for this patient.'),
        ),
        FilledButton(onPressed: attested && !busy ? _save : null, child: const Text('Save diet plan')),
      ]),
    );
  }
}

// ---------------------------------------------------------------------------
// Diet template governance (four-eyes approval)
// ---------------------------------------------------------------------------

class DietTemplatesScreen extends StatefulWidget {
  const DietTemplatesScreen({super.key});
  @override
  State<DietTemplatesScreen> createState() => _DietTemplatesScreenState();
}

class _DietTemplatesScreenState extends State<DietTemplatesScreen> {
  late Future<List<DietTemplateView>> future;

  @override
  void initState() {
    super.initState();
    _load();
  }

  void _load() {
    final s = AppScope.read(context);
    future = s.repo.listDietTemplates(s.session!);
  }

  @override
  Widget build(BuildContext context) {
    final s = AppScope.of(context);
    return Scaffold(
      appBar: AppBar(title: const Text('Diet templates')),
      body: AsyncBuilder<List<DietTemplateView>>(
        future: future,
        builder: (context, list) => ListView(padding: const EdgeInsets.all(12), children: [
          Container(
            padding: const EdgeInsets.all(12),
            decoration: BoxDecoration(color: CC.amberSoft, borderRadius: BorderRadius.circular(12)),
            child: const Text('Templates are drafts until a second clinician (not the author) reviews and approves '
                'the content. Only approved templates can be added to a patient\'s plan.'),
          ),
          ...list.map((t) => Card(
                child: ExpansionTile(
                  title: Text('${t.title} (v${t.version})'),
                  subtitle: Text('${t.status} · ${t.condition} · ${t.phase} · author ${t.authoredBy}'
                      '${t.approvedBy == null ? '' : ' · approved by ${t.approvedBy}'}'),
                  childrenPadding: const EdgeInsets.all(12),
                  expandedCrossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    if (t.sourceNote.isNotEmpty) Text('Source: ${t.sourceNote}', style: const TextStyle(color: CC.muted)),
                    if (t.procedures.isNotEmpty) Text('Procedures: ${t.procedures.join(', ')}'),
                    for (final sec in t.englishSections) ...[
                      const SizedBox(height: 6),
                      Text(sec.heading, style: const TextStyle(fontWeight: FontWeight.w700)),
                      ...sec.points.map((p) => Text('• $p')),
                    ],
                    if (t.status == 'draft')
                      Padding(
                        padding: const EdgeInsets.only(top: 10),
                        child: FilledButton(
                          onPressed: () async {
                            await runGuarded(context, () => s.repo.approveDietTemplate(s.session!, t.id),
                                success: 'Template approved');
                            if (mounted) setState(_load);
                          },
                          child: const Text('I have reviewed this content: approve'),
                        ),
                      ),
                  ],
                ),
              )),
        ]),
      ),
    );
  }
}
