// Models for the server modules: home monitoring, dietary guidance and
// escalation alerts. Map keys match backend/app/serialize.py.

import 'models.dart';

double? asDouble(Object? v) => v == null ? null : (v as num).toDouble();

// ---------------------------------------------------------------------------
// Home monitoring
// ---------------------------------------------------------------------------

/// API names are the backend parameter keys.
enum VitalParameter {
  bloodPressure('blood_pressure', 'mmHg'),
  heartRate('heart_rate', 'bpm'),
  spo2('spo2', '%'),
  temperature('temperature', '°C'),
  weight('weight', 'kg'),
  respiratoryRate('respiratory_rate', '/min'),
  bloodGlucose('blood_glucose', 'mg/dL');

  const VitalParameter(this.api, this.unit);
  final String api;
  final String unit;

  static VitalParameter fromApi(String? s) =>
      VitalParameter.values.firstWhere((p) => p.api == s, orElse: () => heartRate);
}

/// Who produced the number. Device readings are labelled separately from
/// manually typed ones everywhere they are shown.
enum VitalSource {
  patientManual('patient_manual'),
  caregiverManual('caregiver_manual'),
  clinic('clinic'),
  device('device');

  const VitalSource(this.api);
  final String api;
  static VitalSource fromApi(String? s) =>
      VitalSource.values.firstWhere((v) => v.api == s, orElse: () => patientManual);
}

/// Threshold parameters a clinician can configure (component level).
const List<String> kThresholdParameters = [
  'bp_systolic',
  'bp_diastolic',
  'heart_rate',
  'spo2',
  'temperature',
  'weight',
  'weight_gain',
  'respiratory_rate',
  'blood_glucose',
];

class VitalReading {
  VitalReading({
    this.id,
    required this.patientId,
    required this.parameter,
    required this.value,
    this.value2,
    required this.unit,
    required this.measuredAt,
    this.recordedAt,
    required this.source,
    this.deviceModel = '',
    this.deviceId = '',
    this.context = '',
    this.classification = 'pending',
    this.flags = const [],
    this.reviewStatus = ReviewStatus.pending,
    this.reviewedBy,
    this.reviewNote = '',
    this.queuedOffline = false,
  });

  final int? id;
  final int patientId;
  final VitalParameter parameter;
  final double value;
  final double? value2;
  final String unit;
  final DateTime measuredAt;
  final DateTime? recordedAt;
  final VitalSource source;
  final String deviceModel;
  final String deviceId;
  final String context;
  final String classification; // within|attention|urgent|noPlan|notMonitored
  final List<String> flags;
  final ReviewStatus reviewStatus;
  final String? reviewedBy;
  final String reviewNote;
  final bool queuedOffline;

  String get display {
    String f(double v) => v == v.roundToDouble() ? v.toStringAsFixed(0) : v.toStringAsFixed(1);
    return parameter == VitalParameter.bloodPressure && value2 != null
        ? '${f(value)}/${f(value2!)}'
        : f(value);
  }

  factory VitalReading.fromMap(Map<String, Object?> m) => VitalReading(
        id: (m['id'] as num?)?.toInt(),
        patientId: (m['patient_id'] as num).toInt(),
        parameter: VitalParameter.fromApi(m['parameter'] as String?),
        value: (m['value'] as num).toDouble(),
        value2: asDouble(m['value2']),
        unit: (m['unit'] as String?) ?? '',
        measuredAt: parseOrNull(m['measured_at'])!,
        recordedAt: parseOrNull(m['recorded_at']),
        source: VitalSource.fromApi(m['source'] as String?),
        deviceModel: (m['device_model'] as String?) ?? '',
        deviceId: (m['device_id'] as String?) ?? '',
        context: (m['context'] as String?) ?? '',
        classification: (m['classification'] as String?) ?? 'noPlan',
        flags: ((m['flags'] as List?) ?? const []).map((e) => '$e').toList(),
        reviewStatus: enumByName(ReviewStatus.values, m['review_status'] as String?, ReviewStatus.pending),
        reviewedBy: m['reviewed_by'] as String?,
        reviewNote: (m['review_note'] as String?) ?? '',
      );
}

class VitalInput {
  VitalInput({
    required this.parameter,
    required this.value,
    this.value2,
    this.unit,
    required this.measuredAt,
    this.fromDevice = false,
    this.deviceModel = '',
    this.deviceId = '',
    this.context = '',
  });

  final VitalParameter parameter;
  final double value;
  final double? value2;
  final String? unit;
  final DateTime measuredAt;
  final bool fromDevice;
  final String deviceModel;
  final String deviceId;
  final String context;

  Map<String, Object?> toJson() => {
        'parameter': parameter.api,
        'value': value,
        if (value2 != null) 'value2': value2,
        if (unit != null) 'unit': unit,
        'measured_at': measuredAt.toUtc().toIso8601String(),
        if (fromDevice) 'source': 'device',
        'device_model': deviceModel,
        'device_id': deviceId,
        'context': context,
      };
}

class VitalOutcome {
  VitalOutcome({
    required this.reading,
    required this.classification,
    required this.alert,
    required this.messageKeys,
    this.flags = const [],
    this.escalationInstructions = '',
    this.queuedOffline = false,
  });
  final VitalReading reading;
  final String classification;
  final String alert; // ok|contactToday|urgent|info
  final List<String> messageKeys;
  final List<String> flags;
  final String escalationInstructions;
  final bool queuedOffline;
}

class MonitoringThreshold {
  MonitoringThreshold({
    required this.parameter,
    this.alertLow,
    this.alertHigh,
    this.urgentLow,
    this.urgentHigh,
    this.windowDays,
  });
  final String parameter;
  final double? alertLow;
  final double? alertHigh;
  final double? urgentLow;
  final double? urgentHigh;
  final int? windowDays;

  Map<String, Object?> toJson() => {
        'parameter': parameter,
        'alert_low': alertLow,
        'alert_high': alertHigh,
        'urgent_low': urgentLow,
        'urgent_high': urgentHigh,
        'window_days': windowDays,
      };

  factory MonitoringThreshold.fromMap(Map<String, Object?> m) => MonitoringThreshold(
        parameter: m['parameter'] as String,
        alertLow: asDouble(m['alert_low']),
        alertHigh: asDouble(m['alert_high']),
        urgentLow: asDouble(m['urgent_low']),
        urgentHigh: asDouble(m['urgent_high']),
        windowDays: (m['window_days'] as num?)?.toInt(),
      );
}

class MonitoringPlanView {
  MonitoringPlanView({
    this.id,
    required this.patientId,
    this.frequencyInstructions = '',
    this.escalationInstructions = '',
    required this.guidelineRef,
    required this.protocolVersion,
    required this.approvedBy,
    required this.approvalDate,
    this.thresholds = const [],
  });
  final int? id;
  final int patientId;
  final String frequencyInstructions;
  final String escalationInstructions;
  final String guidelineRef;
  final String protocolVersion;
  final String approvedBy;
  final DateTime approvalDate;
  final List<MonitoringThreshold> thresholds;

  Map<String, Object?> toJson() => {
        'frequency_instructions': frequencyInstructions,
        'escalation_instructions': escalationInstructions,
        'guideline_ref': guidelineRef,
        'protocol_version': protocolVersion,
        'approved_by': approvedBy,
        'approval_date': dateOnlyIso(approvalDate),
        'thresholds': thresholds.map((t) => t.toJson()).toList(),
        'attested': true,
      };

  factory MonitoringPlanView.fromMap(Map<String, Object?> m) => MonitoringPlanView(
        id: (m['id'] as num?)?.toInt(),
        patientId: (m['patient_id'] as num).toInt(),
        frequencyInstructions: (m['frequency_instructions'] as String?) ?? '',
        escalationInstructions: (m['escalation_instructions'] as String?) ?? '',
        guidelineRef: (m['guideline_ref'] as String?) ?? '',
        protocolVersion: (m['protocol_version'] as String?) ?? '',
        approvedBy: (m['approved_by'] as String?) ?? '',
        approvalDate: parseOrNull(m['approval_date'])!,
        thresholds: ((m['thresholds'] as List?) ?? const [])
            .map((e) => MonitoringThreshold.fromMap(Map<String, Object?>.from(e as Map)))
            .toList(),
      );
}

String dateOnlyIso(DateTime d) =>
    '${d.year.toString().padLeft(4, '0')}-${d.month.toString().padLeft(2, '0')}-${d.day.toString().padLeft(2, '0')}';

// ---------------------------------------------------------------------------
// Diet
// ---------------------------------------------------------------------------

class DietSection {
  DietSection(this.heading, this.points);
  final String heading;
  final List<String> points;

  factory DietSection.fromMap(Map<String, Object?> m) => DietSection(
      (m['heading'] as String?) ?? '', ((m['points'] as List?) ?? const []).map((e) => '$e').toList());
}

class DietBlock {
  DietBlock({required this.title, required this.language, required this.sections});
  final String title;
  final String language; // language actually used (may be a fallback)
  final List<DietSection> sections;
}

class DietPlanView {
  DietPlanView({
    required this.id,
    required this.patientId,
    required this.phase,
    this.sodiumRestriction = '',
    this.fluidLimitMlPerDay,
    this.diabeticNotes = '',
    this.renalNotes = '',
    this.anticoagulationNotes = '',
    this.otherRestrictions = '',
    this.patientInstructions = '',
    required this.validFrom,
    this.reviewDate,
    required this.approvedBy,
    required this.approvalDate,
    this.blocks = const [],
    this.templateIds = const [],
  });
  final int id;
  final int patientId;
  final String phase;
  final String sodiumRestriction;
  final int? fluidLimitMlPerDay;
  final String diabeticNotes;
  final String renalNotes;
  final String anticoagulationNotes;
  final String otherRestrictions;
  final String patientInstructions;
  final DateTime validFrom;
  final DateTime? reviewDate;
  final String approvedBy;
  final DateTime approvalDate;
  final List<DietBlock> blocks;
  final List<int> templateIds;

  factory DietPlanView.fromMap(Map<String, Object?> m) => DietPlanView(
        id: (m['id'] as num).toInt(),
        patientId: (m['patient_id'] as num).toInt(),
        phase: (m['phase'] as String?) ?? 'any',
        sodiumRestriction: (m['sodium_restriction'] as String?) ?? '',
        fluidLimitMlPerDay: (m['fluid_limit_ml_per_day'] as num?)?.toInt(),
        diabeticNotes: (m['diabetic_notes'] as String?) ?? '',
        renalNotes: (m['renal_notes'] as String?) ?? '',
        anticoagulationNotes: (m['anticoagulation_notes'] as String?) ?? '',
        otherRestrictions: (m['other_restrictions'] as String?) ?? '',
        patientInstructions: (m['patient_instructions'] as String?) ?? '',
        validFrom: parseOrNull(m['valid_from'])!,
        reviewDate: parseOrNull(m['review_date']),
        approvedBy: (m['approved_by'] as String?) ?? '',
        approvalDate: parseOrNull(m['approval_date'])!,
        templateIds: ((m['template_ids'] as List?) ?? const []).map((e) => (e as num).toInt()).toList(),
        blocks: ((m['resolved'] as List?) ?? const []).map((e) {
          final b = Map<String, Object?>.from(e as Map);
          return DietBlock(
            title: (b['title'] as String?) ?? '',
            language: (b['language'] as String?) ?? 'en',
            sections: ((b['sections'] as List?) ?? const [])
                .map((s) => DietSection.fromMap(Map<String, Object?>.from(s as Map)))
                .toList(),
          );
        }).toList(),
      );
}

class DietTemplateView {
  DietTemplateView({
    required this.id,
    required this.key,
    required this.version,
    required this.title,
    required this.phase,
    required this.condition,
    required this.status,
    required this.authoredBy,
    this.approvedBy,
    this.sourceNote = '',
    this.procedures = const [],
    this.englishSections = const [],
  });
  final int id;
  final String key;
  final int version;
  final String title;
  final String phase;
  final String condition;
  final String status; // draft|approved|retired
  final String authoredBy;
  final String? approvedBy;
  final String sourceNote;
  final List<String> procedures;
  final List<DietSection> englishSections;

  factory DietTemplateView.fromMap(Map<String, Object?> m) {
    final content = Map<String, Object?>.from((m['content'] as Map?) ?? const {});
    return DietTemplateView(
      id: (m['id'] as num).toInt(),
      key: m['key'] as String,
      version: (m['version'] as num).toInt(),
      title: (m['title'] as String?) ?? '',
      phase: (m['phase'] as String?) ?? 'any',
      condition: (m['condition'] as String?) ?? 'general',
      status: (m['status'] as String?) ?? 'draft',
      authoredBy: (m['authored_by'] as String?) ?? '',
      approvedBy: m['approved_by'] as String?,
      sourceNote: (m['source_note'] as String?) ?? '',
      procedures: ((m['procedures'] as List?) ?? const []).map((e) => '$e').toList(),
      englishSections: ((content['en'] as List?) ?? const [])
          .map((s) => DietSection.fromMap(Map<String, Object?>.from(s as Map)))
          .toList(),
    );
  }
}

class DietPlanInput {
  DietPlanInput({
    required this.templateIds,
    required this.phase,
    this.sodiumRestriction = '',
    this.fluidLimitMlPerDay,
    this.diabeticNotes = '',
    this.renalNotes = '',
    this.anticoagulationNotes = '',
    this.otherRestrictions = '',
    this.patientInstructions = '',
    required this.validFrom,
    this.reviewDate,
    required this.approvedBy,
    required this.approvalDate,
  });
  final List<int> templateIds;
  final String phase;
  final String sodiumRestriction;
  final int? fluidLimitMlPerDay;
  final String diabeticNotes;
  final String renalNotes;
  final String anticoagulationNotes;
  final String otherRestrictions;
  final String patientInstructions;
  final DateTime validFrom;
  final DateTime? reviewDate;
  final String approvedBy;
  final DateTime approvalDate;

  Map<String, Object?> toJson() => {
        'template_ids': templateIds,
        'phase': phase,
        'sodium_restriction': sodiumRestriction,
        'fluid_limit_ml_per_day': fluidLimitMlPerDay,
        'diabetic_notes': diabeticNotes,
        'renal_notes': renalNotes,
        'anticoagulation_notes': anticoagulationNotes,
        'other_restrictions': otherRestrictions,
        'patient_instructions': patientInstructions,
        'valid_from': dateOnlyIso(validFrom),
        if (reviewDate != null) 'review_date': dateOnlyIso(reviewDate!),
        'approved_by': approvedBy,
        'approval_date': dateOnlyIso(approvalDate),
        'attested': true,
      };
}

// ---------------------------------------------------------------------------
// Escalation alerts
// ---------------------------------------------------------------------------

class AlertItem {
  AlertItem({
    required this.id,
    required this.patientId,
    required this.patientName,
    required this.sourceType,
    required this.sourceId,
    required this.severity,
    required this.summary,
    required this.status,
    required this.createdAt,
    this.acknowledgedBy,
    this.resolvedBy,
    this.resolutionNote = '',
    this.ackOverdue = false,
  });
  final int id;
  final int patientId;
  final String patientName;
  final String sourceType; // inr|vital|symptom
  final int sourceId;
  final String severity; // urgent|attention
  final String summary;
  final String status; // open|acknowledged|resolved
  final DateTime createdAt;
  final String? acknowledgedBy;
  final String? resolvedBy;
  final String resolutionNote;
  final bool ackOverdue;

  factory AlertItem.fromMap(Map<String, Object?> m, {String patientName = ''}) => AlertItem(
        id: (m['id'] as num).toInt(),
        patientId: (m['patient_id'] as num).toInt(),
        patientName: (m['patient_name'] as String?) ?? patientName,
        sourceType: (m['source_type'] as String?) ?? '',
        sourceId: (m['source_id'] as num?)?.toInt() ?? 0,
        severity: (m['severity'] as String?) ?? 'attention',
        summary: (m['summary'] as String?) ?? '',
        status: (m['status'] as String?) ?? 'open',
        createdAt: parseOrNull(m['created_at'])!,
        acknowledgedBy: m['acknowledged_by'] as String?,
        resolvedBy: m['resolved_by'] as String?,
        resolutionNote: (m['resolution_note'] as String?) ?? '',
        ackOverdue: asBool(m['ack_overdue']),
      );
}

/// Credentials issued by the clinic (shown once to staff, never stored on the phone).
class IssuedCredential {
  IssuedCredential({required this.loginId, this.activationCode, this.userId});
  final String loginId;
  final String? activationCode;
  final int? userId;
}

class RegistrationResult {
  RegistrationResult({
    required this.patientId,
    this.patientCode,
    this.activationCode,
    this.caregiver,
  });
  final int patientId;
  final String? patientCode;
  final String? activationCode;
  final IssuedCredential? caregiver;
}

enum ActivationError { invalidCode, weakSecret, totpInvalid, network, other }

class ActivationResult {
  ActivationResult({this.loginOk = false, this.totpSecret, this.otpauthUri, this.error, this.problems = const []});
  final bool loginOk;
  final String? totpSecret;
  final String? otpauthUri;
  final ActivationError? error;
  final List<String> problems;
  bool get needsTotp => totpSecret != null;
}
