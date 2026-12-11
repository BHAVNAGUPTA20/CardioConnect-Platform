// Patient screens for the server modules: home monitoring and dietary guidance.

import 'package:flutter/material.dart';

import '../../core/app_state.dart';
import '../../core/i18n.dart';
import '../../core/theme.dart';
import '../../data/repository.dart';
import '../../domain/inr_engine.dart';
import '../../domain/models.dart';
import '../../domain/module_models.dart';
import '../common/widgets.dart';

AlertLevel vitalAlert(String classification) => switch (classification) {
      'within' => AlertLevel.ok,
      'attention' => AlertLevel.contactToday,
      'urgent' => AlertLevel.urgent,
      _ => AlertLevel.info,
    };

String sourceLabel(Strings t, VitalReading r) =>
    r.source == VitalSource.device && r.deviceModel.isNotEmpty
        ? '${t.get('vit.source.device')} (${r.deviceModel})'
        : t.get('vit.source.${r.source.api}');

// ---------------------------------------------------------------------------
// Home monitoring
// ---------------------------------------------------------------------------

class _VitalsData {
  _VitalsData(this.plan, this.readings);
  final MonitoringPlanView? plan;
  final List<VitalReading> readings;
}

class VitalsScreen extends StatefulWidget {
  const VitalsScreen({super.key});
  @override
  State<VitalsScreen> createState() => _VitalsScreenState();
}

class _VitalsScreenState extends State<VitalsScreen> {
  late Future<_VitalsData> future;

  @override
  void initState() {
    super.initState();
    _load();
  }

  void _load() {
    final s = AppScope.read(context);
    final session = s.session!;
    final pid = session.patientId!;
    future = (() async => _VitalsData(
          await s.repo.getMonitoringPlan(session, pid),
          await s.repo.listVitals(session, pid, limit: 100),
        ))();
  }

  Future<void> _add() async {
    await Navigator.push(context, MaterialPageRoute(builder: (_) => const AddVitalScreen()));
    if (mounted) setState(_load);
  }

  @override
  Widget build(BuildContext context) {
    final t = AppScope.of(context).t;
    return Scaffold(
      appBar: AppBar(title: Text(t.get('vit.title'))),
      floatingActionButton: FloatingActionButton.extended(
        onPressed: _add,
        backgroundColor: CC.saffron,
        foregroundColor: Colors.white,
        icon: const Icon(Icons.add_rounded),
        label: Text(t.get('vit.add'), style: const TextStyle(fontSize: 16)),
      ),
      body: AsyncBuilder<_VitalsData>(
        future: future,
        builder: (context, d) => ListView(padding: const EdgeInsets.fromLTRB(16, 4, 16, 96), children: [
          DraftLanguageNotice(t),
          if (d.plan != null)
            SectionCard(
              icon: Icons.assignment_rounded,
              title: t.get('vit.planInstructions'),
              child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                if (d.plan!.frequencyInstructions.isNotEmpty)
                  Text(d.plan!.frequencyInstructions, style: const TextStyle(fontSize: 17)),
                if (d.plan!.escalationInstructions.isNotEmpty) ...[
                  const SizedBox(height: 8),
                  Text(t.get('vit.escalation'), style: const TextStyle(fontWeight: FontWeight.w700)),
                  Text(d.plan!.escalationInstructions, style: const TextStyle(fontSize: 17)),
                ],
                const SizedBox(height: 6),
                Text(t.get('inr.planBy', {'name': d.plan!.approvedBy, 'date': t.date(d.plan!.approvalDate)}),
                    style: const TextStyle(fontSize: 13, color: CC.muted)),
              ]),
            )
          else
            SectionCard(child: Text(t.get('vit.noPlan'))),
          SectionCard(
            icon: Icons.history_rounded,
            title: t.get('vit.history'),
            child: d.readings.isEmpty
                ? Text(t.get('vit.empty'))
                : Column(children: d.readings.map((r) => _ReadingTile(r: r, t: t)).toList()),
          ),
        ]),
      ),
    );
  }
}

class _ReadingTile extends StatelessWidget {
  const _ReadingTile({required this.r, required this.t});
  final VitalReading r;
  final Strings t;

  @override
  Widget build(BuildContext context) {
    final (fg, bg, _) = CC.forAlert(vitalAlert(r.classification));
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 6),
      child: Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Container(
          width: 84,
          padding: const EdgeInsets.symmetric(vertical: 10),
          decoration: BoxDecoration(color: bg, borderRadius: BorderRadius.circular(12)),
          child: Column(children: [
            Text(r.display, style: TextStyle(fontSize: 18, fontWeight: FontWeight.w800, color: fg)),
            Text(r.unit, style: TextStyle(fontSize: 11, color: fg)),
          ]),
        ),
        const SizedBox(width: 12),
        Expanded(
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Text(t.get('vit.param.${r.parameter.api}'), style: const TextStyle(fontWeight: FontWeight.w700)),
            Text(fmtDateTime(r.measuredAt), style: const TextStyle(color: CC.muted)),
            Text(t.get('vit.class.${r.classification}'), style: TextStyle(color: fg)),
            Row(children: [
              Icon(r.source == VitalSource.device ? Icons.sensors_rounded : Icons.edit_rounded,
                  size: 14, color: CC.muted),
              const SizedBox(width: 4),
              Flexible(child: Text(sourceLabel(t, r), style: const TextStyle(fontSize: 13, color: CC.muted))),
            ]),
            ReviewBadge(r.reviewStatus, t),
            if (r.reviewNote.isNotEmpty)
              Text('${t.get('inr.clinicNote')}: ${r.reviewNote}', style: const TextStyle(fontStyle: FontStyle.italic)),
          ]),
        ),
      ]),
    );
  }
}

class AddVitalScreen extends StatefulWidget {
  const AddVitalScreen({super.key});
  @override
  State<AddVitalScreen> createState() => _AddVitalScreenState();
}

class _AddVitalScreenState extends State<AddVitalScreen> {
  VitalParameter param = VitalParameter.bloodPressure;
  final v1 = TextEditingController();
  final v2 = TextEditingController();
  final deviceCtl = TextEditingController();
  bool fahrenheit = false;
  bool fromDevice = false;
  String context_ = '';
  DateTime measuredAt = DateTime.now();
  String? error;
  bool busy = false;

  double? _num(TextEditingController c) => double.tryParse(c.text.trim().replaceAll(',', '.'));

  Future<void> _save() async {
    final s = AppScope.read(context);
    final t = s.t;
    final a = _num(v1);
    final b = param == VitalParameter.bloodPressure ? _num(v2) : null;
    if (a == null || (param == VitalParameter.bloodPressure && b == null)) {
      setState(() => error = t.get('inr.err.notANumber'));
      return;
    }
    if (fromDevice && deviceCtl.text.trim().isEmpty) {
      setState(() => error = t.get('vit.deviceRequired'));
      return;
    }
    setState(() {
      busy = true;
      error = null;
    });
    try {
      final out = await s.repo.submitVital(
          s.session!,
          s.session!.patientId!,
          VitalInput(
            parameter: param,
            value: a,
            value2: b,
            unit: param == VitalParameter.temperature && fahrenheit ? '°F' : null,
            measuredAt: measuredAt,
            fromDevice: fromDevice,
            deviceModel: fromDevice ? deviceCtl.text.trim() : '',
            context: param == VitalParameter.bloodGlucose ? context_ : '',
          ));
      if (!mounted) return;
      await s.refreshPending();
      if (!mounted) return;
      await Navigator.pushReplacement(context, MaterialPageRoute(builder: (_) => VitalResultScreen(outcome: out)));
    } on ValidationFailed catch (e) {
      setState(() => error = '${t.get('vit.checkValue')}\n${e.problems.join('\n')}');
    } on ConsentRequired {
      setState(() => error = t.get('onboard.privacy.mustAgree'));
    } catch (_) {
      setState(() => error = t.get('common.error'));
    } finally {
      if (mounted) setState(() => busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final t = AppScope.of(context).t;
    final bp = param == VitalParameter.bloodPressure;
    return Scaffold(
      appBar: AppBar(title: Text(t.get('vit.add'))),
      body: ListView(padding: const EdgeInsets.all(20), children: [
        Wrap(
          spacing: 8,
          runSpacing: 8,
          children: VitalParameter.values
              .map((p) => ChoiceChip(
                    label: Text(t.get('vit.param.${p.api}'), style: const TextStyle(fontSize: 16)),
                    selected: p == param,
                    onSelected: (_) => setState(() {
                      param = p;
                      v1.clear();
                      v2.clear();
                    }),
                  ))
              .toList(),
        ),
        const SizedBox(height: 18),
        Row(children: [
          Expanded(
            child: TextField(
              controller: v1,
              keyboardType: const TextInputType.numberWithOptions(decimal: true),
              style: const TextStyle(fontSize: 30, fontWeight: FontWeight.w800, color: CC.navy),
              textAlign: TextAlign.center,
              decoration: InputDecoration(labelText: bp ? t.get('vit.systolic') : t.get('vit.value')),
            ),
          ),
          if (bp) ...[
            const Padding(padding: EdgeInsets.symmetric(horizontal: 8), child: Text('/', style: TextStyle(fontSize: 30))),
            Expanded(
              child: TextField(
                controller: v2,
                keyboardType: const TextInputType.numberWithOptions(decimal: true),
                style: const TextStyle(fontSize: 30, fontWeight: FontWeight.w800, color: CC.navy),
                textAlign: TextAlign.center,
                decoration: InputDecoration(labelText: t.get('vit.diastolic')),
              ),
            ),
          ],
        ]),
        const SizedBox(height: 6),
        Text(param == VitalParameter.temperature && fahrenheit ? '°F' : param.unit,
            style: const TextStyle(color: CC.muted)),
        if (param == VitalParameter.temperature)
          SwitchListTile(
            contentPadding: EdgeInsets.zero,
            value: fahrenheit,
            onChanged: (v) => setState(() => fahrenheit = v),
            title: Text(t.get('vit.fahrenheit')),
          ),
        if (param == VitalParameter.bloodGlucose)
          DropdownButtonFormField<String>(
            value: context_,
            decoration: InputDecoration(labelText: t.get('vit.context')),
            items: ['', 'fasting', 'before_meal', 'after_meal', 'random', 'bedtime']
                .map((c) => DropdownMenuItem(value: c, child: Text(c.isEmpty ? '-' : t.get('vit.ctx.$c'))))
                .toList(),
            onChanged: (v) => setState(() => context_ = v ?? ''),
          ),
        const SizedBox(height: 12),
        OutlinedButton.icon(
          icon: const Icon(Icons.schedule_rounded),
          label: Text('${t.get('vit.measuredAt')}: ${fmtDateTime(measuredAt)}'),
          onPressed: () async {
            final d = await pickDate(context,
                initial: measuredAt, first: DateTime.now().subtract(const Duration(days: 30)), last: DateTime.now());
            if (d == null || !context.mounted) return;
            final tm = await showTimePicker(context: context, initialTime: TimeOfDay.fromDateTime(measuredAt));
            if (tm == null) return;
            final picked = DateTime(d.year, d.month, d.day, tm.hour, tm.minute);
            setState(() => measuredAt = picked.isAfter(DateTime.now()) ? DateTime.now() : picked);
          },
        ),
        const SizedBox(height: 8),
        // Patient-entered vs device-generated values are always distinguished.
        SwitchListTile(
          contentPadding: EdgeInsets.zero,
          value: fromDevice,
          onChanged: (v) => setState(() => fromDevice = v),
          title: Text(t.get('vit.fromDevice')),
          subtitle: Text(fromDevice ? t.get('vit.source.device') : t.get('vit.typedByMe')),
        ),
        if (fromDevice)
          TextField(controller: deviceCtl, decoration: InputDecoration(labelText: t.get('vit.deviceModel'))),
        if (error != null)
          Container(
            margin: const EdgeInsets.only(top: 12),
            padding: const EdgeInsets.all(12),
            decoration: BoxDecoration(color: CC.redSoft, borderRadius: BorderRadius.circular(12)),
            child: Text(error!, style: const TextStyle(color: CC.red, fontSize: 16)),
          ),
        const SizedBox(height: 16),
        FilledButton(onPressed: busy ? null : _save, child: Text(t.get('vit.submit'))),
        const SizedBox(height: 12),
        EmergencyCard(t),
      ]),
    );
  }
}

class VitalResultScreen extends StatelessWidget {
  const VitalResultScreen({super.key, required this.outcome});
  final VitalOutcome outcome;

  @override
  Widget build(BuildContext context) {
    final t = AppScope.of(context).t;
    final level = vitalAlert(outcome.classification);
    final (fg, bg, icon) = CC.forAlert(level);
    final r = outcome.reading;
    return Scaffold(
      appBar: AppBar(title: Text(t.get('vit.title'))),
      body: ListView(padding: const EdgeInsets.all(20), children: [
        Container(
          padding: const EdgeInsets.all(20),
          decoration: BoxDecoration(color: bg, borderRadius: BorderRadius.circular(22)),
          child: Column(children: [
            Icon(icon, color: fg, size: 48),
            Text('${t.get('vit.param.${r.parameter.api}')}  ${r.display} ${r.unit}',
                textAlign: TextAlign.center, style: TextStyle(fontSize: 26, fontWeight: FontWeight.w800, color: fg)),
            Text(t.get('vit.class.${outcome.classification}'),
                textAlign: TextAlign.center, style: TextStyle(fontSize: 19, fontWeight: FontWeight.w700, color: fg)),
            Text(sourceLabel(t, r), style: const TextStyle(color: CC.muted)),
          ]),
        ),
        const SizedBox(height: 16),
        if (outcome.queuedOffline)
          Padding(
            padding: const EdgeInsets.only(bottom: 12),
            child: Text(t.get('sync.queued'), style: const TextStyle(fontWeight: FontWeight.w700, color: CC.amber)),
          ),
        DraftLanguageNotice(t),
        SafetyMessages(outcome.messageKeys, t, color: fg),
        if (outcome.escalationInstructions.isNotEmpty && level != AlertLevel.ok)
          SectionCard(
            icon: Icons.assignment_rounded,
            title: t.get('vit.escalation'),
            child: Text(outcome.escalationInstructions, style: const TextStyle(fontSize: 17)),
          ),
        if (level == AlertLevel.urgent) ...[
          FilledButton.icon(
            style: FilledButton.styleFrom(backgroundColor: CC.red),
            onPressed: () => dial('108'),
            icon: const Icon(Icons.call_rounded),
            label: Text(t.get('home.call108')),
          ),
          const SizedBox(height: 10),
        ],
        OutlinedButton(onPressed: () => Navigator.pop(context), child: Text(t.get('common.done'))),
      ]),
    );
  }
}

// ---------------------------------------------------------------------------
// Dietary guidance (patient view of the clinician-approved plan)
// ---------------------------------------------------------------------------

class DietScreen extends StatelessWidget {
  const DietScreen({super.key});

  @override
  Widget build(BuildContext context) {
    final s = AppScope.of(context);
    final t = s.t;
    final session = s.session!;
    return Scaffold(
      appBar: AppBar(title: Text(t.get('diet.title'))),
      body: AsyncBuilder<DietPlanView?>(
        future: s.repo.getDietPlan(session, session.patientId!, lang: s.language.code),
        builder: (context, plan) {
          if (plan == null) {
            return ListView(padding: const EdgeInsets.all(16), children: [
              SectionCard(child: Text(t.get('diet.none'), style: const TextStyle(fontSize: 17))),
            ]);
          }
          final restrictions = <(String, String)>[
            if (plan.fluidLimitMlPerDay != null)
              (t.get('diet.fluidTitle'), t.get('diet.fluid', {'ml': '${plan.fluidLimitMlPerDay}'})),
            if (plan.sodiumRestriction.isNotEmpty) (t.get('diet.salt'), plan.sodiumRestriction),
            if (plan.anticoagulationNotes.isNotEmpty) (t.get('diet.anticoag'), plan.anticoagulationNotes),
            if (plan.diabeticNotes.isNotEmpty) (t.get('diet.diabetes'), plan.diabeticNotes),
            if (plan.renalNotes.isNotEmpty) (t.get('diet.renal'), plan.renalNotes),
            if (plan.otherRestrictions.isNotEmpty) (t.get('diet.other'), plan.otherRestrictions),
          ];
          return ListView(padding: const EdgeInsets.all(16), children: [
            if (restrictions.isNotEmpty || plan.patientInstructions.isNotEmpty)
              SectionCard(
                icon: Icons.rule_rounded,
                title: t.get('diet.instructions'),
                color: CC.saffronSoft,
                child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                  if (plan.patientInstructions.isNotEmpty)
                    Padding(
                      padding: const EdgeInsets.only(bottom: 8),
                      child: Text(plan.patientInstructions,
                          style: const TextStyle(fontSize: 17, fontWeight: FontWeight.w600)),
                    ),
                  for (final (k, v) in restrictions) LabelValue(k, v),
                ]),
              ),
            for (final b in plan.blocks)
              SectionCard(
                icon: Icons.restaurant_rounded,
                title: b.title,
                child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                  if (b.language != s.language.code)
                    Text(t.get('diet.languageNote', {'lang': AppLanguage.fromCode(b.language).nativeName}),
                        style: const TextStyle(fontSize: 13, color: CC.muted, fontStyle: FontStyle.italic)),
                  for (final sec in b.sections) ...[
                    const SizedBox(height: 8),
                    Text(sec.heading, style: const TextStyle(fontSize: 17, fontWeight: FontWeight.w700, color: CC.navy)),
                    for (final pt in sec.points)
                      Padding(
                        padding: const EdgeInsets.only(top: 4, left: 4),
                        child: Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
                          const Padding(
                              padding: EdgeInsets.only(top: 7), child: Icon(Icons.circle, size: 7, color: CC.teal)),
                          const SizedBox(width: 8),
                          Expanded(child: Text(pt, style: const TextStyle(fontSize: 16, height: 1.4))),
                        ]),
                      ),
                  ],
                ]),
              ),
            Text(t.get('diet.approvedBy', {'name': plan.approvedBy, 'date': t.date(plan.approvalDate)}),
                style: const TextStyle(fontSize: 13, color: CC.muted)),
            if (plan.reviewDate != null)
              Text(t.get('diet.review', {'date': t.date(plan.reviewDate)}),
                  style: const TextStyle(fontSize: 13, color: CC.muted)),
          ]);
        },
      ),
    );
  }
}
