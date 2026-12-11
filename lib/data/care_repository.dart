// CareRepository: the single interface the dashboards talk to.
//
// Two implementations:
//   * Repository     (repository.dart)      offline demo mode on this phone (SQLCipher)
//   * ApiRepository  (api_repository.dart)  production mode: CardioConnect server
//
// The method signatures match the original offline repository, so the patient,
// caregiver and clinician dashboards work unchanged with either backend.

import 'dart:typed_data';

import '../domain/inr_engine.dart';
import '../domain/models.dart';
import '../domain/module_models.dart';
import '../domain/symptom_engine.dart';

class AccessDenied implements Exception {
  AccessDenied(this.reason);
  final String reason;
  @override
  String toString() => 'AccessDenied: $reason';
}

class ConsentRequired implements Exception {
  @override
  String toString() => 'ConsentRequired: core-care consent is not active';
}

class ValidationFailed implements Exception {
  ValidationFailed(this.problems);
  final List<String> problems;
  @override
  String toString() => 'ValidationFailed: ${problems.join(' ')}';
}

/// The server could not be reached and the action could not be queued.
class NetworkUnavailable implements Exception {
  NetworkUnavailable([this.detail = '']);
  final String detail;
  @override
  String toString() => 'NetworkUnavailable $detail';
}

/// The server ended the session (expired, revoked, signed out elsewhere).
class SessionExpired implements Exception {
  @override
  String toString() => 'SessionExpired';
}

class Session {
  Session(this.user) : startedAt = DateTime.now();
  final AppUser user;
  final DateTime startedAt;
  UserRole get role => user.role;
  int get userId => user.id!;
  String get actorName => user.displayName;
  bool get isClinician => role == UserRole.clinician;
  int? get patientId => user.patientId;
}

enum LoginError {
  unknownUser,
  wrongPin,
  locked,
  inactive,
  caregiverNotAuthorised,
  notActivated,
  totpRequired,
  network,
  serverError,
}

class LoginResult {
  LoginResult.ok(this.session)
      : error = null,
        lockedUntil = null,
        remainingAttempts = null;
  LoginResult.fail(this.error, {this.lockedUntil, this.remainingAttempts})
      : session = null;
  final Session? session;
  final LoginError? error;
  final DateTime? lockedUntil;
  final int? remainingAttempts;
}

class SubmitInrOutcome {
  SubmitInrOutcome({
    required this.check,
    this.requiresConfirmation = false,
    this.saved,
    this.evaluation,
    this.queuedOffline = false,
  });
  final InrEntryCheck check;
  final bool requiresConfirmation;
  final InrResult? saved;
  final InrEvaluation? evaluation;

  /// True when there was no network: the result is stored on the phone, will be
  /// sent automatically, and the evaluation shown is provisional (same rules,
  /// last known plan).
  final bool queuedOffline;
}

class PatientSummary {
  PatientSummary({
    required this.patient,
    this.profile,
    this.plan,
    this.latestInr,
    this.prescription,
    this.nextAppointment,
    this.hasMonitoringPlan = false,
    this.hasDietPlan = false,
  });
  final Patient patient;
  final SurgicalProfile? profile;
  final InrPlan? plan;
  final InrResult? latestInr;
  final AnticoagPrescription? prescription;
  final Appointment? nextAppointment;
  final bool hasMonitoringPlan;
  final bool hasDietPlan;

  DateTime? get nextInrDate => plan?.nextTestDate ?? prescription?.nextInrDate;
}

class Flagged<T> {
  Flagged(this.item, this.patientId, this.patientName);
  final T item;
  final int patientId;
  final String patientName;
}

class DashboardData {
  DashboardData({
    required this.totalPatients,
    required this.byProcedure,
    required this.mechanicalValve,
    required this.missingPlan,
    required this.belowRange,
    required this.aboveRange,
    required this.critical,
    required this.awaitingVerification,
    required this.pendingReports,
    required this.symptomsAttention,
    required this.overdueInr,
    required this.upcoming,
    required this.openMessages,
    required this.openPrivacyRequests,
    this.alerts = const [],
    this.vitalsAttention = const [],
  });
  final int totalPatients;
  final Map<ProcedureType, int> byProcedure;
  final List<Flagged<SurgicalProfile>> mechanicalValve;
  final List<Flagged<SurgicalProfile?>> missingPlan;
  final List<Flagged<InrResult>> belowRange;
  final List<Flagged<InrResult>> aboveRange;
  final List<Flagged<InrResult>> critical;
  final List<Flagged<InrResult>> awaitingVerification;
  final List<Flagged<MedicalReport>> pendingReports;
  final List<Flagged<SymptomReportRecord>> symptomsAttention;
  final List<Flagged<DateTime>> overdueInr;
  final List<Flagged<Appointment>> upcoming;
  final List<Flagged<CareMessage>> openMessages;
  final List<Flagged<PrivacyRequest>> openPrivacyRequests;
  final List<AlertItem> alerts;
  final List<Flagged<VitalReading>> vitalsAttention;
}

abstract class CareRepository {
  /// True when connected to the CardioConnect server (production mode).
  bool get isRemote;

  /// Home monitoring, diet and escalation alerts need the server.
  bool get supportsModules;

  DateTime now();

  // --- authentication --------------------------------------------------------
  Future<LoginResult> login(UserRole role, String loginId, String pin, {String? totpCode});
  Future<ActivationResult> activate(UserRole role, String identifier, String activationCode, String newSecret,
      {String? totpCode});
  Future<void> logout(Session s);
  Future<void> changePin(Session s, String oldPin, String newPin);
  Future<int> createClinician(Session? s, {required String loginId, required String name, required String pin});
  Future<IssuedCredential> createStaffAccount(Session s,
      {required String loginId, required String name, required UserRole role, String? pin});
  Future<IssuedCredential> resetCredentials(Session s, int userId);
  Future<List<AppUser>> listStaff(Session s);

  /// Forgotten PIN / lost phone: new activation code for a patient's own account.
  Future<IssuedCredential> resetPatientCredentials(Session s, int patientId);

  // --- patients ----------------------------------------------------------------
  Future<RegistrationResult> registerPatientWithCredentials(
    Session s, {
    required Patient patient,
    required SurgicalProfile profile,
    required Map<ConsentPurpose, bool> consents,
    String? patientPin,
  });
  Future<List<Patient>> listPatients(Session s);
  Future<Patient> getPatient(Session s, int patientId);
  Future<SurgicalProfile?> getProfile(Session s, int patientId);
  Future<void> updateProfile(Session s, SurgicalProfile p);
  Future<void> setLanguage(Session s, int patientId, AppLanguage lang);
  Future<void> setCaregiverAuthorisation(Session s, int patientId, bool allow);
  Future<IssuedCredential> createCaregiverWithCredentials(Session s, int patientId,
      {required String name, required String mobile, String? pin});
  Future<PatientSummary> getSummary(Session s, int patientId);

  // --- INR ------------------------------------------------------------------------
  Future<InrPlan?> getActivePlan(Session s, int patientId);
  Future<List<InrPlan>> listPlans(Session s, int patientId);
  Future<int> savePlan(Session s, InrPlan plan);
  Future<void> deactivatePlan(Session s, int patientId, String reason);
  Future<void> setNextInrDate(Session s, int patientId, DateTime date);
  Future<List<InrResult>> listInrResults(Session s, int patientId, {int? limit});
  Future<SubmitInrOutcome> submitInr(
    Session s,
    int patientId, {
    required String rawValue,
    required DateTime sampleDate,
    String labName = '',
    String? attachmentPath,
    bool confirmed = false,
  });
  Future<void> reviewInr(Session s, int resultId, ReviewStatus status, String note);

  // --- medicines ---------------------------------------------------------------------
  Future<AnticoagPrescription?> getActivePrescription(Session s, int patientId);
  Future<List<AnticoagPrescription>> listPrescriptions(Session s, int patientId);
  Future<int> savePrescription(Session s, AnticoagPrescription rx);
  Future<List<Medication>> listMedications(Session s, int patientId, {bool activeOnly = true});
  Future<int> saveMedication(Session s, Medication m);
  Future<void> logDose(Session s, int patientId, int medicationId, DateTime day, bool taken, {String note = ''});
  Future<List<DoseLog>> listDoseLogs(Session s, int patientId, {DateTime? since});

  // --- reports, symptoms, messages, visits, notes ----------------------------------------
  Future<int> addReport(Session s, MedicalReport r);
  Future<List<MedicalReport>> listReports(Session s, int patientId);
  Future<void> reviewReport(Session s, int reportId, String comment);

  /// Bytes of an attachment: a local file path (offline mode) or "doc:<id>" (server).
  Future<Uint8List> fetchDocument(String path);
  Future<(SymptomAssessment, int)> submitSymptoms(
    Session s,
    int patientId,
    Map<SymptomId, SymptomAnswer> answers, {
    String freeText = '',
    AppLanguage? freeTextLanguage,
  });
  Future<List<SymptomReportRecord>> listSymptomReports(Session s, int patientId);
  Future<void> reviewSymptoms(Session s, int id, String note);
  Future<int> sendMessage(Session s, int patientId, String text, AppLanguage lang);
  Future<List<CareMessage>> listMessages(Session s, int patientId);
  Future<void> replyMessage(Session s, int messageId, String reply);
  Future<List<Appointment>> listAppointments(Session s, int patientId, {bool upcomingOnly = false});
  Future<int> saveAppointment(Session s, Appointment a);
  Future<void> deleteAppointment(Session s, int id);
  Future<int> addClinicalNote(Session s, int patientId, String text);
  Future<List<ClinicalNote>> listClinicalNotes(Session s, int patientId);

  // --- consent & privacy ------------------------------------------------------------------
  Future<bool> hasConsent(int patientId, ConsentPurpose purpose);
  Future<Map<ConsentPurpose, ConsentRecord?>> getConsents(Session s, int patientId);
  Future<void> setConsent(Session s, int patientId, ConsentPurpose purpose, bool granted);
  Future<int> createPrivacyRequest(Session s, int patientId, PrivacyRequestType type, String details);
  Future<List<PrivacyRequest>> listPrivacyRequests(Session s, {int? patientId});
  Future<void> resolvePrivacyRequest(Session s, int id, PrivacyRequestStatus status, String resolution);
  Future<Map<String, Object?>> exportPatientData(Session s, int patientId);
  Future<List<String>> erasePatient(Session s, int patientId,
      {required bool retainClinicalRecord, required String reason});

  // --- governance ---------------------------------------------------------------------------
  Future<int> recordIncident(Session s, SecurityIncident i);
  Future<List<SecurityIncident>> listIncidents(Session s);
  Future<ProtocolNote?> getProtocolNote(Session s, String category);
  Future<void> saveProtocolNote(Session s, String category, String note, String version);
  Future<DashboardData> dashboard(Session s);
  Future<List<AuditEntry>> listAudit(Session s, {int? patientId, int limit = 500});
  Future<int?> verifyAuditChain(Session s);
  Future<Map<String, Object?>> exportAll(Session s);
  Future<void> restoreAll(Session s, Map<String, Object?> data);

  // --- modules (server only) -----------------------------------------------------------------
  Future<MonitoringPlanView?> getMonitoringPlan(Session s, int patientId);
  Future<void> saveMonitoringPlan(Session s, int patientId, MonitoringPlanView plan);
  Future<VitalOutcome> submitVital(Session s, int patientId, VitalInput input);
  Future<List<VitalReading>> listVitals(Session s, int patientId, {VitalParameter? parameter, int limit = 50});
  Future<void> reviewVital(Session s, int readingId, String note);
  Future<DietPlanView?> getDietPlan(Session s, int patientId, {String? lang});
  Future<void> saveDietPlan(Session s, int patientId, DietPlanInput input);
  Future<List<DietTemplateView>> listDietTemplates(Session s);
  Future<List<DietTemplateView>> dietSuggestions(Session s, int patientId, String phase);
  Future<void> approveDietTemplate(Session s, int templateId);
  Future<List<AlertItem>> listAlerts(Session s, {String status = 'active'});
  Future<void> acknowledgeAlert(Session s, int alertId, String note);
  Future<void> resolveAlert(Session s, int alertId, String note);

  // --- offline outbox -----------------------------------------------------------------------
  /// Number of submissions waiting on this phone for the network.
  Future<int> pendingSubmissions();

  /// Queued submissions the server refused (e.g. a duplicate or an invalid value).
  /// They are kept so the person is told; they are never silently dropped.
  Future<int> rejectedSubmissions();

  /// Remove rejected submissions after the person has been told.
  Future<void> discardRejected();

  /// Try to send queued submissions now. Returns how many were sent.
  Future<int> flushOutbox();
}
