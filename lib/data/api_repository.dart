// Production implementation of CareRepository: talks to the CardioConnect server.
//
// The server is authoritative for access control, clinical classification and
// audit. When the phone has no network, patient submissions (INR, vitals,
// symptoms, adherence, messages, documents) are queued in the outbox and the
// patient sees a PROVISIONAL result from the same deterministic rules, using the
// last plan received, clearly marked "will be sent when online".

import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

import 'package:path/path.dart' as p;

import '../domain/inr_engine.dart';
import '../domain/models.dart';
import '../domain/module_models.dart';
import '../domain/symptom_engine.dart';
import 'api_client.dart';
import 'care_repository.dart';
import 'outbox.dart';

String _ymd(DateTime d) => dateOnlyIso(d);

List<Map<String, Object?>> _items(Object? json) {
  if (json is Map && json['items'] is List) {
    return (json['items'] as List).map((e) => Map<String, Object?>.from(e as Map)).toList();
  }
  if (json is List) return json.map((e) => Map<String, Object?>.from(e as Map)).toList();
  return const [];
}

Map<String, Object?>? _map(Object? json) => json == null ? null : Map<String, Object?>.from(json as Map);

class ApiRepository implements CareRepository {
  ApiRepository(this.api, {KeyValueStore? store, DateTime Function()? clock})
      : store = store ?? SecureKeyValueStore(),
        _now = clock ?? DateTime.now;

  final ApiClient api;
  final KeyValueStore store;
  final DateTime Function() _now;
  final InrEngine _inr = const InrEngine();
  final SymptomEngine _sym = const SymptomEngine();

  Outbox? _outbox;
  int? _userId;

  @override
  bool get isRemote => true;

  @override
  bool get supportsModules => true;

  @override
  DateTime now() => _now();

  /// Converts server errors into the exceptions the screens already handle.
  Future<T> _guard<T>(Future<T> Function() f) async {
    try {
      return await f();
    } on ApiException catch (e) {
      if (e.status == 404) throw AccessDenied('not found');
      if (e.status == 403 && e.code == 'consent_required') throw ConsentRequired();
      if (e.status == 403) throw AccessDenied(e.code ?? 'forbidden');
      if (e.status == 401) throw SessionExpired();
      if (e.status == 422 || e.status == 409 || e.status == 400 || e.status == 413 || e.status == 415) {
        throw ValidationFailed(e.problems);
      }
      rethrow;
    }
  }

  // ===========================================================================
  // Authentication
  // ===========================================================================

  Future<Session> _startSession(Map<String, Object?> j) async {
    api.setTokens(j['access_token'] as String, j['refresh_token'] as String);
    final u = AppUser.fromMap(Map<String, Object?>.from(j['user'] as Map));
    final ctx = _map(j['context']) ?? const {};
    final ids = ((ctx['patient_ids'] as List?) ?? const []).map((e) => (e as num).toInt()).toList();
    final user = AppUser(
      id: u.id,
      role: u.role,
      loginId: u.loginId,
      displayName: u.displayName,
      pinHash: '',
      salt: '',
      patientId: u.role == UserRole.patient ? u.patientId : (ids.isEmpty ? null : ids.first),
    );
    _userId = user.id;
    _outbox = Outbox(store, user.id!);
    // Send anything queued earlier on this phone by this user.
    flushOutbox().ignore();
    return Session(user);
  }

  @override
  Future<LoginResult> login(UserRole role, String loginId, String pin, {String? totpCode}) async {
    try {
      final j = await api.post('/auth/login',
          {'role': role.name, 'identifier': loginId.trim(), 'secret': pin, 'totp_code': totpCode},
          auth: false);
      return LoginResult.ok(await _startSession(_map(j)!));
    } on NetworkUnavailable {
      return LoginResult.fail(LoginError.network);
    } on ApiException catch (e) {
      final d = e.detail ?? const {};
      switch (e.status) {
        case 401:
          if (e.code == 'totp_required') return LoginResult.fail(LoginError.totpRequired);
          final remaining = (d['remaining'] as num?)?.toInt();
          return remaining == null
              ? LoginResult.fail(LoginError.unknownUser)
              : LoginResult.fail(LoginError.wrongPin, remainingAttempts: remaining);
        case 423:
          return LoginResult.fail(LoginError.locked, lockedUntil: parseOrNull(d['locked_until']));
        case 403:
          if (e.code == 'not_activated') return LoginResult.fail(LoginError.notActivated);
          if (e.code == 'caregiver_not_authorised') return LoginResult.fail(LoginError.caregiverNotAuthorised);
          return LoginResult.fail(LoginError.inactive);
        case 409:
          return LoginResult.fail(LoginError.unknownUser);
        case 429:
          return LoginResult.fail(LoginError.locked);
        default:
          return LoginResult.fail(LoginError.serverError);
      }
    }
  }

  @override
  Future<ActivationResult> activate(UserRole role, String identifier, String activationCode, String newSecret,
      {String? totpCode}) async {
    try {
      final j = _map(await api.post(
          '/auth/activate',
          {
            'role': role.name,
            'identifier': identifier.trim(),
            'activation_code': activationCode.trim(),
            'new_secret': newSecret,
            'totp_code': totpCode,
          },
          auth: false))!;
      if (j['totp_required'] == true) {
        return ActivationResult(totpSecret: j['totp_secret'] as String?, otpauthUri: j['otpauth_uri'] as String?);
      }
      // Activation succeeded; the user signs in normally next (no session kept here).
      api.clearTokens();
      return ActivationResult(loginOk: true);
    } on NetworkUnavailable {
      return ActivationResult(error: ActivationError.network);
    } on ApiException catch (e) {
      final err = switch (e.code) {
        'invalid_activation' => ActivationError.invalidCode,
        'weak_secret' => ActivationError.weakSecret,
        'totp_invalid' => ActivationError.totpInvalid,
        _ => ActivationError.other,
      };
      return ActivationResult(error: err, problems: e.problems);
    }
  }

  @override
  Future<void> logout(Session s) async {
    try {
      await api.post('/auth/logout', null);
    } catch (_) {
      // Best effort: tokens are discarded locally either way.
    }
    api.clearTokens();
    _outbox = null;
    _userId = null;
  }

  @override
  Future<void> changePin(Session s, String oldPin, String newPin) =>
      _guard(() => api.post('/auth/change-secret', {'old_secret': oldPin, 'new_secret': newPin}));

  @override
  Future<int> createClinician(Session? s, {required String loginId, required String name, required String pin}) =>
      throw UnsupportedError('Use createStaffAccount with the server (activation codes, no PINs).');

  @override
  Future<IssuedCredential> createStaffAccount(Session s,
      {required String loginId, required String name, required UserRole role, String? pin}) {
    return _guard(() async {
      final j = _map(await api.post('/staff', {'login_id': loginId, 'display_name': name, 'role': role.name}))!;
      final u = _map(j['user'])!;
      return IssuedCredential(
          loginId: u['login_id'] as String,
          activationCode: j['activation_code'] as String?,
          userId: (u['id'] as num).toInt());
    });
  }

  @override
  Future<IssuedCredential> resetCredentials(Session s, int userId) => _guard(() async {
        final j = _map(await api.post('/staff/users/$userId/reset', null))!;
        return IssuedCredential(
            loginId: j['login_id'] as String, activationCode: j['activation_code'] as String?, userId: userId);
      });

  @override
  Future<List<AppUser>> listStaff(Session s) => _guard(() async {
        final list = (await api.get('/staff')) as List;
        return list.map((e) {
          final m = Map<String, Object?>.from(e as Map);
          return AppUser(
            id: (m['id'] as num).toInt(),
            role: enumByName(UserRole.values, m['role'] as String?, UserRole.clinician),
            loginId: m['login_id'] as String,
            displayName: m['display_name'] as String,
            pinHash: '',
            salt: '',
            isActive: m['is_active'] != false,
          );
        }).toList();
      });

  @override
  Future<IssuedCredential> resetPatientCredentials(Session s, int patientId) => _guard(() async {
        final j = _map(await api.post('/patients/$patientId/reset-credentials', null))!;
        return IssuedCredential(
            loginId: j['login_id'] as String,
            activationCode: j['activation_code'] as String?,
            userId: (j['user_id'] as num?)?.toInt());
      });

  // ===========================================================================
  // Patients
  // ===========================================================================

  @override
  Future<RegistrationResult> registerPatientWithCredentials(
    Session s, {
    required Patient patient,
    required SurgicalProfile profile,
    required Map<ConsentPurpose, bool> consents,
    String? patientPin,
  }) =>
      _guard(() async {
        final body = {
          'name': patient.name,
          'dob': _ymd(patient.dateOfBirth),
          'sex': patient.sex,
          'mobile': patient.mobile,
          'district': patient.district,
          'pin_code': patient.pinCode,
          'language': patient.language.code,
          'emergency_contact_name': patient.emergencyContactName,
          'emergency_contact_phone': patient.emergencyContactPhone,
          'hospital_ref': patient.hospitalRef,
          'profile': profile.toApiMap(),
          'consents': {for (final e in consents.entries) e.key.name: e.value},
          if (patient.caregiverName.trim().isNotEmpty && patient.caregiverPhone.trim().isNotEmpty)
            'caregiver': {'name': patient.caregiverName.trim(), 'phone': patient.caregiverPhone.trim()},
          'is_synthetic': patient.isSynthetic,
        };
        final j = _map(await api.post('/patients', body))!;
        final cg = _map(j['caregiver']);
        return RegistrationResult(
          patientId: (_map(j['patient'])!['id'] as num).toInt(),
          patientCode: j['patient_code'] as String?,
          activationCode: j['activation_code'] as String?,
          caregiver: cg == null
              ? null
              : IssuedCredential(loginId: cg['login_id'] as String, activationCode: cg['activation_code'] as String?),
        );
      });

  @override
  Future<List<Patient>> listPatients(Session s) => _guard(() async {
        final out = <Patient>[];
        var offset = 0;
        while (true) {
          final j = _map(await api.get('/patients', query: {'limit': '200', 'offset': '$offset'}))!;
          final page = _items(j).map(Patient.fromMap).toList();
          out.addAll(page);
          offset += page.length;
          if (page.isEmpty || offset >= ((j['total'] as num?)?.toInt() ?? 0)) break;
        }
        return out;
      });

  @override
  Future<Patient> getPatient(Session s, int patientId) =>
      _guard(() async => Patient.fromMap(_map(await api.get('/patients/$patientId'))!));

  @override
  Future<SurgicalProfile?> getProfile(Session s, int patientId) => _guard(() async {
        final j = _map(await api.get('/patients/$patientId/profile'));
        return j == null ? null : SurgicalProfile.fromMap(j);
      });

  @override
  Future<void> updateProfile(Session s, SurgicalProfile prof) =>
      _guard(() => api.put('/patients/${prof.patientId}/profile', prof.toApiMap()));

  @override
  Future<void> setLanguage(Session s, int patientId, AppLanguage lang) =>
      _guard(() => api.put('/patients/$patientId/language', {'language': lang.code}));

  @override
  Future<void> setCaregiverAuthorisation(Session s, int patientId, bool allow) =>
      _guard(() => api.put('/patients/$patientId/caregiver-authorisation', {'allow': allow}));

  @override
  Future<IssuedCredential> createCaregiverWithCredentials(Session s, int patientId,
          {required String name, required String mobile, String? pin}) =>
      _guard(() async {
        final j = _map(await api.post('/patients/$patientId/caregivers', {'name': name, 'phone': mobile}))!;
        return IssuedCredential(
            loginId: j['login_id'] as String,
            activationCode: j['activation_code'] as String?,
            userId: (j['user_id'] as num?)?.toInt());
      });

  String _summaryKey(int pid) => 'cc_cache_summary_u${_userId}_p$pid';

  PatientSummary _summaryFrom(Map<String, Object?> j) {
    T? opt<T>(String k, T Function(Map<String, Object?>) f) => j[k] == null ? null : f(_map(j[k])!);
    return PatientSummary(
      patient: Patient.fromMap(_map(j['patient'])!),
      profile: opt('profile', SurgicalProfile.fromMap),
      plan: opt('plan', InrPlan.fromMap),
      latestInr: opt('latest_inr', InrResult.fromMap),
      prescription: opt('prescription', AnticoagPrescription.fromMap),
      nextAppointment: opt('next_appointment', Appointment.fromMap),
      hasMonitoringPlan: asBool(j['has_monitoring_plan']),
      hasDietPlan: asBool(j['has_diet_plan']),
    );
  }

  @override
  Future<PatientSummary> getSummary(Session s, int patientId) async {
    try {
      final j = _map(await _guard(() => api.get('/patients/$patientId/summary')))!;
      // Small offline cache (own patient only) so the home screen and provisional
      // INR evaluation work without network.
      if (s.role == UserRole.patient || s.role == UserRole.caregiver) {
        await store.write(_summaryKey(patientId), jsonEncode(j));
      }
      return _summaryFrom(j);
    } on NetworkUnavailable {
      final cached = await store.read(_summaryKey(patientId));
      if (cached == null) rethrow;
      return _summaryFrom(Map<String, Object?>.from(jsonDecode(cached) as Map));
    }
  }

  // ===========================================================================
  // INR
  // ===========================================================================

  Map<String, Object?> _planBody(InrPlan plan) => {
        'anticoagulant': plan.anticoagulant,
        'target_inr': plan.targetInr,
        'lower_limit': plan.lowerLimit,
        'upper_limit': plan.upperLimit,
        'critical_low': plan.criticalLow,
        'critical_high': plan.criticalHigh,
        'repeat_instructions': plan.repeatTestingInstructions,
        'next_test_date': plan.nextTestDate == null ? null : _ymd(plan.nextTestDate!),
        'guideline_ref': plan.guidelineReference,
        'protocol_version': plan.protocolVersion,
        'approved_by': plan.approvedBy,
        'approval_date': plan.approvalDate == null ? null : _ymd(plan.approvalDate!),
        'effective_from': _ymd(plan.effectiveFrom),
        'patient_instructions': plan.patientInstructions,
        // The clinician ticked the attestation box in PlanEditorScreen before this call.
        'attested': true,
      };

  @override
  Future<InrPlan?> getActivePlan(Session s, int patientId) => _guard(() async {
        final j = _map(await api.get('/patients/$patientId/inr-plan'));
        return j == null ? null : InrPlan.fromMap(j);
      });

  @override
  Future<List<InrPlan>> listPlans(Session s, int patientId) =>
      _guard(() async => _items(await api.get('/patients/$patientId/inr-plans')).map(InrPlan.fromMap).toList());

  @override
  Future<int> savePlan(Session s, InrPlan plan) => _guard(() async {
        final j = _map(await api.post('/patients/${plan.patientId}/inr-plans', _planBody(plan)))!;
        return (j['id'] as num).toInt();
      });

  @override
  Future<void> deactivatePlan(Session s, int patientId, String reason) =>
      _guard(() => api.post('/patients/$patientId/inr-plans/deactivate', {'reason': reason}));

  @override
  Future<void> setNextInrDate(Session s, int patientId, DateTime date) =>
      _guard(() => api.put('/patients/$patientId/next-inr-date', {'next_test_date': _ymd(date)}));

  @override
  Future<List<InrResult>> listInrResults(Session s, int patientId, {int? limit}) => _guard(() async =>
      _items(await api.get('/patients/$patientId/inr-results', query: {'limit': '${limit ?? 200}'}))
          .map(InrResult.fromMap)
          .toList());

  SubmitInrOutcome _inrOutcome(Map<String, Object?> j) {
    final c = _map(j['check'])!;
    final err = c['error'] as String?;
    final check = InrEntryCheck.fromServer(
      (c['value'] as num?)?.toDouble(),
      err == null ? null : enumByName(InrEntryError.values, err, InrEntryError.notANumber),
      c['needs_confirmation'] == true,
    );
    if (j['result'] == null) {
      return SubmitInrOutcome(check: check, requiresConfirmation: check.isValid && check.needsConfirmation);
    }
    final e = _map(j['evaluation'])!;
    return SubmitInrOutcome(
      check: check,
      saved: InrResult.fromMap(_map(j['result'])!),
      evaluation: InrEvaluation(
        classification: enumByName(
            InrClassification.values, e['classification'] as String?, InrClassification.noApprovedPlan),
        alert: enumByName(AlertLevel.values, e['alert'] as String?, AlertLevel.info),
        messageKeys: ((e['message_keys'] as List?) ?? const []).map((x) => '$x').toList(),
        planId: (e['plan_id'] as num?)?.toInt(),
        lower: (e['lower'] as num?)?.toDouble(),
        upper: (e['upper'] as num?)?.toDouble(),
      ),
    );
  }

  Future<int> _uploadFile(int patientId, String localPath, String docType, DateTime date, String notes,
      String idempotencyKey) async {
    final bytes = await File(localPath).readAsBytes();
    final j = _map(await api.postMultipart('/patients/$patientId/documents',
        fields: {'doc_type': docType, 'investigation_date': _ymd(date), 'notes': notes},
        bytes: bytes,
        filename: p.basename(localPath),
        idempotencyKey: idempotencyKey))!;
    return (j['id'] as num).toInt();
  }

  @override
  Future<SubmitInrOutcome> submitInr(
    Session s,
    int patientId, {
    required String rawValue,
    required DateTime sampleDate,
    String labName = '',
    String? attachmentPath,
    bool confirmed = false,
  }) async {
    final key = newIdempotencyKey();
    final body = <String, Object?>{
      'value': rawValue,
      'sample_date': _ymd(sampleDate),
      'lab_name': labName,
      'confirmed': confirmed,
    };
    try {
      return await _guard(() async {
        if (attachmentPath != null) {
          body['document_id'] = await _uploadFile(patientId, attachmentPath, 'inrReport', sampleDate, '', '$key-doc');
        }
        return _inrOutcome(_map(await api.post('/patients/$patientId/inr-results', body, idempotencyKey: key))!);
      });
    } on NetworkUnavailable {
      // Offline: validate and evaluate locally with the last known plan, queue for sending.
      final check = _inr.checkEntry(raw: rawValue, sampleDate: sampleDate, now: _now(), existing: const []);
      if (!check.isValid) return SubmitInrOutcome(check: check);
      if (check.needsConfirmation && !confirmed) return SubmitInrOutcome(check: check, requiresConfirmation: true);
      InrPlan? plan;
      final cached = await store.read(_summaryKey(patientId));
      if (cached != null) {
        final pj = (jsonDecode(cached) as Map)['plan'];
        if (pj != null) plan = InrPlan.fromMap(Map<String, Object?>.from(pj as Map));
      }
      final ev = _inr.evaluate(check.value!, plan);
      body['confirmed'] = true;
      await _queue('inr', '/patients/$patientId/inr-results', body, key,
          attachmentPath: attachmentPath,
          attachmentFields: attachmentPath == null
              ? null
              : {'doc_type': 'inrReport', 'investigation_date': _ymd(sampleDate), 'notes': ''});
      final provisional = InrResult(
        patientId: patientId,
        value: check.value!,
        sampleDate: sampleDate,
        labName: labName,
        enteredByUserId: s.userId,
        enteredByRole: s.role,
        enteredAt: _now(),
        classification: ev.classification.name,
        planId: ev.planId,
        planLower: ev.lower,
        planUpper: ev.upper,
      );
      return SubmitInrOutcome(check: check, saved: provisional, evaluation: ev, queuedOffline: true);
    }
  }

  @override
  Future<void> reviewInr(Session s, int resultId, ReviewStatus status, String note) =>
      _guard(() => api.post('/inr-results/$resultId/review', {'status': status.name, 'note': note}));

  // ===========================================================================
  // Medicines
  // ===========================================================================

  @override
  Future<AnticoagPrescription?> getActivePrescription(Session s, int patientId) async {
    final all = await listPrescriptions(s, patientId);
    for (final r in all) {
      if (r.isActive) return r;
    }
    return null;
  }

  @override
  Future<List<AnticoagPrescription>> listPrescriptions(Session s, int patientId) => _guard(() async =>
      _items(await api.get('/patients/$patientId/prescriptions')).map(AnticoagPrescription.fromMap).toList());

  @override
  Future<int> savePrescription(Session s, AnticoagPrescription rx) => _guard(() async {
        final j = _map(await api.post('/patients/${rx.patientId}/prescriptions', {
          'drug': rx.drug,
          'tablet_strength': rx.tabletStrength,
          'weekly_dose_mg': rx.weeklyDoseMg,
          'effective_from': _ymd(rx.effectiveFrom),
          'next_inr_date': rx.nextInrDate == null ? null : _ymd(rx.nextInrDate!),
          'instructions': rx.instructions,
          'prescribed_by': rx.prescribedBy,
          'attested': true,
        }))!;
        return (j['id'] as num).toInt();
      });

  @override
  Future<List<Medication>> listMedications(Session s, int patientId, {bool activeOnly = true}) =>
      _guard(() async => _items(await api.get('/patients/$patientId/medications', query: {'active_only': '$activeOnly'}))
          .map(Medication.fromMap)
          .toList());

  @override
  Future<int> saveMedication(Session s, Medication m) => _guard(() async {
        final body = {
          'name': m.name,
          'dose': m.dose,
          'frequency': m.frequency,
          'timing': m.timing,
          'instructions': m.instructions,
          'is_anticoagulant': m.isAnticoagulant,
          'is_active': m.isActive,
          'reminder_times': m.reminderTimes,
        };
        final j = _map(m.id == null
            ? await api.post('/patients/${m.patientId}/medications', body)
            : await api.put('/medications/${m.id}', body))!;
        return (j['id'] as num).toInt();
      });

  @override
  Future<void> logDose(Session s, int patientId, int medicationId, DateTime day, bool taken,
      {String note = ''}) async {
    final body = {'medication_id': medicationId, 'day': _ymd(day), 'taken': taken, 'note': note};
    final key = newIdempotencyKey();
    try {
      await _guard(() => api.post('/patients/$patientId/dose-logs', body, idempotencyKey: key));
    } on NetworkUnavailable {
      await _queue('dose', '/patients/$patientId/dose-logs', body, key);
    }
  }

  @override
  Future<List<DoseLog>> listDoseLogs(Session s, int patientId, {DateTime? since}) => _guard(() async =>
      _items(await api.get('/patients/$patientId/dose-logs', query: {if (since != null) 'since': _ymd(since)}))
          .map(DoseLog.fromMap)
          .toList());

  // ===========================================================================
  // Reports, symptoms, messages, appointments, notes
  // ===========================================================================

  @override
  Future<int> addReport(Session s, MedicalReport r) async {
    final key = newIdempotencyKey();
    try {
      return await _guard(() => _uploadFile(r.patientId, r.filePath, r.type.name, r.investigationDate, r.notes, key));
    } on NetworkUnavailable {
      await _queue('document', '/patients/${r.patientId}/documents', const {}, key,
          attachmentPath: r.filePath,
          attachmentFields: {'doc_type': r.type.name, 'investigation_date': _ymd(r.investigationDate), 'notes': r.notes});
      return -1;
    }
  }

  @override
  Future<List<MedicalReport>> listReports(Session s, int patientId) => _guard(() async =>
      _items(await api.get('/patients/$patientId/documents', query: {'limit': '200'})).map(MedicalReport.fromMap).toList());

  @override
  Future<void> reviewReport(Session s, int reportId, String comment) =>
      _guard(() => api.post('/documents/$reportId/review', {'comment': comment}));

  @override
  Future<Uint8List> fetchDocument(String path) async {
    if (path.startsWith('doc:')) {
      final id = int.parse(path.substring(4));
      return _guard(() => api.getBytes('/documents/$id/content'));
    }
    return File(path).readAsBytes();
  }

  @override
  Future<(SymptomAssessment, int)> submitSymptoms(
    Session s,
    int patientId,
    Map<SymptomId, SymptomAnswer> answers, {
    String freeText = '',
    AppLanguage? freeTextLanguage,
  }) async {
    // Same deterministic rules as the server (enforced by shared test vectors),
    // so guidance is shown even without network.
    final assessment = _sym.assess(answers);
    final body = {
      'answers': {for (final e in answers.entries) e.key.name: e.value.toJson()},
      'free_text': freeText,
      'free_text_language': freeTextLanguage?.code ?? '',
    };
    final key = newIdempotencyKey();
    try {
      final j = _map(await _guard(() => api.post('/patients/$patientId/symptoms', body, idempotencyKey: key)))!;
      return (assessment, (_map(j['report'])!['id'] as num).toInt());
    } on NetworkUnavailable {
      await _queue('symptoms', '/patients/$patientId/symptoms', body, key);
      return (assessment, -1);
    }
  }

  @override
  Future<List<SymptomReportRecord>> listSymptomReports(Session s, int patientId) => _guard(() async =>
      _items(await api.get('/patients/$patientId/symptoms', query: {'limit': '200'}))
          .map(SymptomReportRecord.fromMap)
          .toList());

  @override
  Future<void> reviewSymptoms(Session s, int id, String note) =>
      _guard(() => api.post('/symptoms/$id/review', {'note': note}));

  @override
  Future<int> sendMessage(Session s, int patientId, String text, AppLanguage lang) async {
    final body = {'text': text, 'language': lang.code};
    final key = newIdempotencyKey();
    try {
      final j = _map(await _guard(() => api.post('/patients/$patientId/messages', body, idempotencyKey: key)))!;
      return (j['id'] as num).toInt();
    } on NetworkUnavailable {
      await _queue('message', '/patients/$patientId/messages', body, key);
      return -1;
    }
  }

  @override
  Future<List<CareMessage>> listMessages(Session s, int patientId) => _guard(() async =>
      _items(await api.get('/patients/$patientId/messages', query: {'limit': '200'})).map(CareMessage.fromMap).toList());

  @override
  Future<void> replyMessage(Session s, int messageId, String reply) =>
      _guard(() => api.post('/messages/$messageId/reply', {'reply': reply}));

  @override
  Future<List<Appointment>> listAppointments(Session s, int patientId, {bool upcomingOnly = false}) =>
      _guard(() async => _items(await api.get('/patients/$patientId/appointments', query: {'upcoming': '$upcomingOnly'}))
          .map(Appointment.fromMap)
          .toList());

  @override
  Future<int> saveAppointment(Session s, Appointment a) => _guard(() async {
        final j = _map(await api.post('/patients/${a.patientId}/appointments',
            {'date_time': a.dateTime.toUtc().toIso8601String(), 'place': a.place, 'purpose': a.purpose}))!;
        return (j['id'] as num).toInt();
      });

  @override
  Future<void> deleteAppointment(Session s, int id) => _guard(() => api.delete('/appointments/$id'));

  @override
  Future<int> addClinicalNote(Session s, int patientId, String text) => _guard(() async {
        final j = _map(await api.post('/patients/$patientId/notes', {'text': text}))!;
        return (j['id'] as num).toInt();
      });

  @override
  Future<List<ClinicalNote>> listClinicalNotes(Session s, int patientId) => _guard(() async =>
      _items(await api.get('/patients/$patientId/notes', query: {'limit': '200'})).map(ClinicalNote.fromMap).toList());

  // ===========================================================================
  // Consent and privacy
  // ===========================================================================

  @override
  Future<bool> hasConsent(int patientId, ConsentPurpose purpose) async {
    final j = _map(await _guard(() => api.get('/patients/$patientId/consents')))!;
    final c = _map(j[purpose.name]);
    return c != null && asBool(c['granted']);
  }

  @override
  Future<Map<ConsentPurpose, ConsentRecord?>> getConsents(Session s, int patientId) => _guard(() async {
        final j = _map(await api.get('/patients/$patientId/consents'))!;
        return {
          for (final p in ConsentPurpose.values) p: j[p.name] == null ? null : ConsentRecord.fromMap(_map(j[p.name])!)
        };
      });

  @override
  Future<void> setConsent(Session s, int patientId, ConsentPurpose purpose, bool granted) =>
      _guard(() => api.post('/patients/$patientId/consents', {'purpose': purpose.name, 'granted': granted}));

  @override
  Future<int> createPrivacyRequest(Session s, int patientId, PrivacyRequestType type, String details) =>
      _guard(() async {
        final j = _map(await api.post('/patients/$patientId/privacy-requests', {'type': type.name, 'details': details}))!;
        return (j['id'] as num).toInt();
      });

  @override
  Future<List<PrivacyRequest>> listPrivacyRequests(Session s, {int? patientId}) => _guard(() async => _items(
          patientId == null
              ? await api.get('/privacy-requests', query: {'limit': '200'})
              : await api.get('/patients/$patientId/privacy-requests'))
      .map(PrivacyRequest.fromMap)
      .toList());

  @override
  Future<void> resolvePrivacyRequest(Session s, int id, PrivacyRequestStatus status, String resolution) =>
      _guard(() => api.post('/privacy-requests/$id/resolve', {'status': status.name, 'resolution': resolution}));

  @override
  Future<Map<String, Object?>> exportPatientData(Session s, int patientId) =>
      _guard(() async => _map(await api.get('/patients/$patientId/export'))!);

  @override
  Future<List<String>> erasePatient(Session s, int patientId,
          {required bool retainClinicalRecord, required String reason}) =>
      _guard(() async {
        await api.post('/patients/$patientId/erase', {'retain_clinical_record': retainClinicalRecord, 'reason': reason});
        return const <String>[];
      });

  // ===========================================================================
  // Governance
  // ===========================================================================

  @override
  Future<int> recordIncident(Session s, SecurityIncident i) => _guard(() async {
        final j = _map(await api.post('/incidents', {
          'detected_at': i.detectedAt.toUtc().toIso8601String(),
          'description': i.description,
          'severity': i.severity,
          'actions_taken': i.actionsTaken,
        }))!;
        return (j['id'] as num).toInt();
      });

  @override
  Future<List<SecurityIncident>> listIncidents(Session s) =>
      _guard(() async => _items(await api.get('/incidents')).map(SecurityIncident.fromMap).toList());

  @override
  Future<ProtocolNote?> getProtocolNote(Session s, String category) => _guard(() async {
        final j = _map(await api.get('/protocol-notes/$category'));
        return j == null ? null : ProtocolNote.fromMap(j);
      });

  @override
  Future<void> saveProtocolNote(Session s, String category, String note, String version) =>
      _guard(() => api.put('/protocol-notes/$category', {'note': note, 'version': version}));

  List<Flagged<T>> _flagged<T>(Object? list, T Function(Map<String, Object?>) f) => _items(list)
      .map((e) => Flagged<T>(f(_map(e['item'])!), (e['patient_id'] as num).toInt(), (e['patient_name'] as String?) ?? ''))
      .toList();

  @override
  Future<DashboardData> dashboard(Session s) => _guard(() async {
        final j = _map(await api.get('/dashboard'))!;
        final byProc = <ProcedureType, int>{};
        (_map(j['by_procedure']) ?? const {}).forEach((k, v) => byProc[ProcedureType.fromName(k)] = (v as num).toInt());
        return DashboardData(
          totalPatients: (j['total_patients'] as num).toInt(),
          byProcedure: byProc,
          mechanicalValve: _flagged(j['mechanical_valve'], SurgicalProfile.fromMap),
          missingPlan: _items(j['missing_plan'])
              .map((e) => Flagged<SurgicalProfile?>(e['item'] == null ? null : SurgicalProfile.fromMap(_map(e['item'])!),
                  (e['patient_id'] as num).toInt(), (e['patient_name'] as String?) ?? ''))
              .toList(),
          belowRange: _flagged(j['below_range'], InrResult.fromMap),
          aboveRange: _flagged(j['above_range'], InrResult.fromMap),
          critical: _flagged(j['critical'], InrResult.fromMap),
          awaitingVerification: _flagged(j['awaiting_verification'], InrResult.fromMap),
          pendingReports: _flagged(j['pending_reports'], MedicalReport.fromMap),
          symptomsAttention: _flagged(j['symptoms_attention'], SymptomReportRecord.fromMap),
          overdueInr: _flagged(j['overdue_inr'], (m) => parseOrNull(m['due'])!),
          upcoming: _flagged(j['upcoming'], Appointment.fromMap),
          openMessages: _flagged(j['open_messages'], CareMessage.fromMap),
          openPrivacyRequests: const [],
          vitalsAttention: _flagged(j['vitals_attention'], VitalReading.fromMap),
          alerts: _items(j['alerts'])
              .map((e) => AlertItem.fromMap(_map(e['item'])!, patientName: (e['patient_name'] as String?) ?? ''))
              .toList(),
        );
      });

  @override
  Future<List<AuditEntry>> listAudit(Session s, {int? patientId, int limit = 500}) => _guard(() async => _items(
          await api.get('/audit', query: {'limit': '${limit > 200 ? 200 : limit}', if (patientId != null) 'patient_id': '$patientId'}))
      .map(AuditEntry.fromMap)
      .toList());

  @override
  Future<int?> verifyAuditChain(Session s) => _guard(() async {
        final j = _map(await api.get('/audit/verify'))!;
        if (j['intact'] == true) return null;
        final broken = _map(j['broken']) ?? const {};
        return broken.isEmpty ? -1 : (broken.values.first as num).toInt();
      });

  @override
  Future<Map<String, Object?>> exportAll(Session s) =>
      throw UnsupportedError('Server backups are encrypted and run by the operator (see docs/DEPLOYMENT.md).');

  @override
  Future<void> restoreAll(Session s, Map<String, Object?> data) =>
      throw UnsupportedError('Server restore is an operator procedure (see docs/DEPLOYMENT.md).');

  // ===========================================================================
  // Modules: home monitoring, diet, alerts
  // ===========================================================================

  @override
  Future<MonitoringPlanView?> getMonitoringPlan(Session s, int patientId) => _guard(() async {
        final j = _map(await api.get('/patients/$patientId/monitoring-plan'));
        return j == null ? null : MonitoringPlanView.fromMap(j);
      });

  @override
  Future<void> saveMonitoringPlan(Session s, int patientId, MonitoringPlanView plan) =>
      _guard(() => api.post('/patients/$patientId/monitoring-plans', plan.toJson()));

  VitalOutcome _vitalOutcome(Map<String, Object?> j) {
    final e = _map(j['evaluation'])!;
    return VitalOutcome(
      reading: VitalReading.fromMap(_map(j['reading'])!),
      classification: e['classification'] as String,
      alert: e['alert'] as String,
      messageKeys: ((e['message_keys'] as List?) ?? const []).map((x) => '$x').toList(),
      flags: ((e['flags'] as List?) ?? const []).map((x) => '$x').toList(),
      escalationInstructions: (e['escalation_instructions'] as String?) ?? '',
    );
  }

  @override
  Future<VitalOutcome> submitVital(Session s, int patientId, VitalInput input) async {
    final key = newIdempotencyKey();
    final body = input.toJson();
    try {
      return _vitalOutcome(_map(await _guard(() => api.post('/patients/$patientId/vitals', body, idempotencyKey: key)))!);
    } on NetworkUnavailable {
      // No provisional thresholds offline: the reading is queued and the
      // patient is reminded of the emergency signs.
      await _queue('vital', '/patients/$patientId/vitals', body, key);
      return VitalOutcome(
        reading: VitalReading(
          patientId: patientId,
          parameter: input.parameter,
          value: input.value,
          value2: input.value2,
          unit: input.parameter.unit,
          measuredAt: input.measuredAt,
          source: input.fromDevice
              ? VitalSource.device
              : (s.role == UserRole.caregiver ? VitalSource.caregiverManual : VitalSource.patientManual),
          deviceModel: input.deviceModel,
          classification: 'queued',
          queuedOffline: true,
        ),
        classification: 'queued',
        alert: 'info',
        messageKeys: const ['vit.msg.queued', 'vit.msg.emergencySigns'],
        queuedOffline: true,
      );
    }
  }

  @override
  Future<List<VitalReading>> listVitals(Session s, int patientId, {VitalParameter? parameter, int limit = 50}) =>
      _guard(() async => _items(await api.get('/patients/$patientId/vitals',
              query: {'limit': '$limit', if (parameter != null) 'parameter': parameter.api}))
          .map(VitalReading.fromMap)
          .toList());

  @override
  Future<void> reviewVital(Session s, int readingId, String note) =>
      _guard(() => api.post('/vitals/$readingId/review', {'note': note}));

  @override
  Future<DietPlanView?> getDietPlan(Session s, int patientId, {String? lang}) => _guard(() async {
        final j = _map(await api.get('/patients/$patientId/diet-plan', query: {if (lang != null) 'lang': lang}));
        return j == null ? null : DietPlanView.fromMap(j);
      });

  @override
  Future<void> saveDietPlan(Session s, int patientId, DietPlanInput input) =>
      _guard(() => api.post('/patients/$patientId/diet-plans', input.toJson()));

  @override
  Future<List<DietTemplateView>> listDietTemplates(Session s) =>
      _guard(() async => _items(await api.get('/diet/templates')).map(DietTemplateView.fromMap).toList());

  @override
  Future<List<DietTemplateView>> dietSuggestions(Session s, int patientId, String phase) => _guard(() async =>
      _items(await api.get('/patients/$patientId/diet-suggestions', query: {'phase': phase}))
          .map(DietTemplateView.fromMap)
          .toList());

  @override
  Future<void> approveDietTemplate(Session s, int templateId) =>
      _guard(() => api.post('/diet/templates/$templateId/approve', null));

  @override
  Future<List<AlertItem>> listAlerts(Session s, {String status = 'active'}) => _guard(() async =>
      _items(await api.get('/alerts', query: {'status': status, 'limit': '200'})).map((m) => AlertItem.fromMap(m)).toList());

  @override
  Future<void> acknowledgeAlert(Session s, int alertId, String note) =>
      _guard(() => api.post('/alerts/$alertId/acknowledge', {'note': note}));

  @override
  Future<void> resolveAlert(Session s, int alertId, String note) =>
      _guard(() => api.post('/alerts/$alertId/resolve', {'note': note}));

  // ===========================================================================
  // Outbox
  // ===========================================================================

  Future<void> _queue(String kind, String path, Map<String, Object?> body, String key,
      {String? attachmentPath, Map<String, String>? attachmentFields}) async {
    final box = _outbox;
    if (box == null) throw NetworkUnavailable('not signed in');
    await box.add(OutboxEntry(
      id: newIdempotencyKey(),
      kind: kind,
      path: path,
      body: body,
      idempotencyKey: key,
      createdAt: _now(),
      attachmentPath: attachmentPath,
      attachmentFields: attachmentFields,
    ));
  }

  @override
  Future<int> pendingSubmissions() async => await _outbox?.pendingCount() ?? 0;

  @override
  Future<int> rejectedSubmissions() async => await _outbox?.rejectedCount() ?? 0;

  @override
  Future<void> discardRejected() async => _outbox?.removeRejected();

  bool _flushing = false;

  @override
  Future<int> flushOutbox() async {
    final box = _outbox;
    if (box == null || _flushing || !api.hasSession) return 0;
    _flushing = true;
    var sent = 0;
    try {
      final entries = await box.load();
      for (final e in List.of(entries)) {
        if (e.failed) continue;
        try {
          final pid = int.parse(e.path.split('/')[2]);
          if (e.kind == 'document') {
            final f = e.attachmentFields!;
            await _uploadFile(pid, e.attachmentPath!, f['doc_type']!, DateTime.parse(f['investigation_date']!),
                f['notes'] ?? '', e.idempotencyKey);
          } else {
            if (e.attachmentPath != null && !e.body.containsKey('document_id')) {
              final f = e.attachmentFields!;
              e.body['document_id'] = await _uploadFile(pid, e.attachmentPath!, f['doc_type']!,
                  DateTime.parse(f['investigation_date']!), f['notes'] ?? '', '${e.idempotencyKey}-doc');
            }
            await api.post(e.path, e.body, idempotencyKey: e.idempotencyKey);
          }
          entries.remove(e);
          sent++;
          await box.save(entries);
        } on NetworkUnavailable {
          break; // still offline; keep the rest in order
        } on ApiException catch (err) {
          e.attempts++;
          e.lastError = err.code ?? 'HTTP ${err.status}';
          if (err.status >= 400 && err.status < 500 && err.status != 408 && err.status != 429) {
            e.failed = true; // rejected by the server: needs the user's attention
          }
          await box.save(entries);
          if (!e.failed) break;
        } on FileSystemException catch (err) {
          e.failed = true;
          e.lastError = 'attachment missing: ${err.message}';
          await box.save(entries);
        }
      }
    } finally {
      _flushing = false;
    }
    return sent;
  }
}
