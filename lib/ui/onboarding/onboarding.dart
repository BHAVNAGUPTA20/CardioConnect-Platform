import 'package:flutter/foundation.dart' show kDebugMode;
import 'package:flutter/material.dart';
import 'package:flutter/services.dart' show Clipboard, ClipboardData;

import '../../core/app_state.dart';
import '../../core/security.dart';
import '../../core/server_config.dart';
import '../../data/api_client.dart';
import '../../core/theme.dart';
import '../../data/db_open.dart' show secureStorage;
import '../../data/repository.dart';
import '../../data/seed.dart';
import '../../domain/models.dart';
import '../../domain/module_models.dart';
import '../common/widgets.dart';

// ---------------------------------------------------------------------------
// Language picker (used in onboarding and profile)
// ---------------------------------------------------------------------------

class LanguagePicker extends StatelessWidget {
  const LanguagePicker({super.key, required this.selected, required this.onSelect});
  final AppLanguage selected;
  final ValueChanged<AppLanguage> onSelect;

  @override
  Widget build(BuildContext context) {
    return Column(
      children: AppLanguage.values.map((l) {
        final sel = l == selected;
        return Padding(
          padding: const EdgeInsets.symmetric(vertical: 6),
          child: Material(
            color: sel ? CC.tealSoft : Colors.white,
            shape: RoundedRectangleBorder(
              borderRadius: BorderRadius.circular(18),
              side: BorderSide(color: sel ? CC.teal : const Color(0xFFE2DCCF), width: sel ? 2 : 1),
            ),
            child: InkWell(
              borderRadius: BorderRadius.circular(18),
              onTap: () => onSelect(l),
              child: Padding(
                padding: const EdgeInsets.symmetric(horizontal: 20, vertical: 18),
                child: Row(children: [
                  Expanded(
                    child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                      Text(l.nativeName,
                          style: const TextStyle(
                              fontSize: 22, fontWeight: FontWeight.w700, color: CC.navy)),
                      if (l != AppLanguage.en)
                        Text(l.englishName,
                            style: const TextStyle(fontSize: 14, color: CC.muted)),
                    ]),
                  ),
                  if (l == AppLanguage.gbm || l == AppLanguage.kfy)
                    const Padding(
                      padding: EdgeInsets.only(right: 8),
                      child: Chip(
                        label: Text('Draft', style: TextStyle(fontSize: 12)),
                        visualDensity: VisualDensity.compact,
                      ),
                    ),
                  Icon(sel ? Icons.radio_button_checked : Icons.radio_button_off,
                      color: sel ? CC.teal : CC.muted),
                ]),
              ),
            ),
          ),
        );
      }).toList(),
    );
  }
}

// ---------------------------------------------------------------------------
// Onboarding: language -> welcome -> privacy notice
// ---------------------------------------------------------------------------

class OnboardingFlow extends StatefulWidget {
  const OnboardingFlow({super.key});
  @override
  State<OnboardingFlow> createState() => _OnboardingFlowState();
}

class _OnboardingFlowState extends State<OnboardingFlow> {
  int step = 0;
  bool readNotice = false;

  @override
  Widget build(BuildContext context) {
    final s = AppScope.of(context);
    final t = s.t;
    Widget body;
    switch (step) {
      case 0:
        body = ListView(padding: const EdgeInsets.all(20), children: [
          const SizedBox(height: 12),
          const Icon(Icons.favorite_rounded, color: CC.saffron, size: 56),
          const SizedBox(height: 8),
          Text(t.get('lang.choose.title'),
              style: Theme.of(context).textTheme.headlineSmall?.copyWith(
                  color: CC.navy, fontWeight: FontWeight.w800)),
          const SizedBox(height: 6),
          Text(t.get('lang.choose.subtitle'), style: const TextStyle(color: CC.muted)),
          const SizedBox(height: 16),
          LanguagePicker(
              selected: s.language,
              onSelect: (l) => s.setLanguage(l, persistToPatient: false)),
          const SizedBox(height: 8),
          DraftLanguageNotice(t),
          const SizedBox(height: 12),
          FilledButton(
              onPressed: () => setState(() => step = 1), child: Text(t.get('common.next'))),
        ]);
        break;
      case 1:
        body = ListView(padding: const EdgeInsets.all(20), children: [
          const SizedBox(height: 24),
          Center(
            child: Container(
              width: 96,
              height: 96,
              decoration: const BoxDecoration(color: CC.navy, shape: BoxShape.circle),
              child: const Icon(Icons.monitor_heart_rounded, color: Colors.white, size: 52),
            ),
          ),
          const SizedBox(height: 20),
          Text(t.get('onboard.welcome.title'),
              textAlign: TextAlign.center,
              style: Theme.of(context).textTheme.headlineSmall?.copyWith(
                  color: CC.navy, fontWeight: FontWeight.w800)),
          const SizedBox(height: 6),
          Text(t.get('app.tagline'),
              textAlign: TextAlign.center,
              style: const TextStyle(color: CC.teal, fontWeight: FontWeight.w600)),
          const SizedBox(height: 18),
          Text(t.get('onboard.welcome.body'),
              textAlign: TextAlign.center, style: const TextStyle(fontSize: 18)),
          const SizedBox(height: 18),
          Card(
            color: CC.redSoft,
            child: Padding(
              padding: const EdgeInsets.all(16),
              child: Row(children: [
                const Icon(Icons.emergency_rounded, color: CC.red),
                const SizedBox(width: 12),
                Expanded(
                    child: Text(t.get('onboard.notEmergency'),
                        style: const TextStyle(fontWeight: FontWeight.w600))),
              ]),
            ),
          ),
          const SizedBox(height: 18),
          FilledButton(
              onPressed: () => setState(() => step = 2), child: Text(t.get('common.next'))),
          TextButton(
              onPressed: () => setState(() => step = 0), child: Text(t.get('common.back'))),
        ]);
        break;
      default:
        body = ListView(padding: const EdgeInsets.all(20), children: [
          Text(t.get('onboard.privacy.title'),
              style: Theme.of(context).textTheme.headlineSmall?.copyWith(
                  color: CC.navy, fontWeight: FontWeight.w800)),
          const SizedBox(height: 12),
          SectionCard(
            icon: Icons.lock_rounded,
            title: t.get('privacy.notice'),
            child: Text(t.get('onboard.privacy.body'), style: const TextStyle(fontSize: 17)),
          ),
          for (final p in ConsentPurpose.values)
            SectionCard(
              title: t.get('consent.${p.name}.title'),
              child: Text(t.get('consent.${p.name}.body')),
            ),
          CheckboxListTile(
            value: readNotice,
            onChanged: (v) => setState(() => readNotice = v ?? false),
            title: Text(t.get('onboard.privacy.agree'),
                style: const TextStyle(fontWeight: FontWeight.w600)),
            controlAffinity: ListTileControlAffinity.leading,
          ),
          const SizedBox(height: 8),
          FilledButton(
            onPressed: readNotice ? () => s.completeOnboarding() : null,
            child: Text(t.get('common.next')),
          ),
          TextButton(
              onPressed: () => setState(() => step = 1), child: Text(t.get('common.back'))),
        ]);
    }
    return Scaffold(body: SafeArea(child: body));
  }
}

// ---------------------------------------------------------------------------
// First run: no users in database
// ---------------------------------------------------------------------------

class FirstRunSetupScreen extends StatefulWidget {
  const FirstRunSetupScreen({super.key});
  @override
  State<FirstRunSetupScreen> createState() => _FirstRunSetupScreenState();
}

class _FirstRunSetupScreenState extends State<FirstRunSetupScreen> {
  bool busy = false;
  final idCtl = TextEditingController();
  final nameCtl = TextEditingController();
  final pinCtl = TextEditingController();

  Future<void> _loadDemo() async {
    final s = AppScope.read(context);
    setState(() => busy = true);
    try {
      await seedDemoData(s.repo as Repository);
      await secureStorage.write(key: 'demo_loaded', value: 'true');
      s.setDbEmpty(false);
    } catch (e) {
      if (mounted) showSnack(context, 'Demo load failed: $e', error: true);
    } finally {
      if (mounted) setState(() => busy = false);
    }
  }

  Future<void> _createClinician() async {
    final s = AppScope.read(context);
    if (idCtl.text.trim().isEmpty || nameCtl.text.trim().isEmpty) {
      showSnack(context, 'Staff ID and name are required.', error: true);
      return;
    }
    if (!isAcceptablePin(pinCtl.text)) {
      showSnack(context, 'PIN must be 4-6 digits and not trivial.', error: true);
      return;
    }
    setState(() => busy = true);
    try {
      await s.repo.createClinician(null,
          loginId: idCtl.text.trim(), name: nameCtl.text.trim(), pin: pinCtl.text);
      s.setDbEmpty(false);
    } catch (e) {
      if (mounted) showSnack(context, '$e', error: true);
    } finally {
      if (mounted) setState(() => busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(title: const Text('CardioConnect setup')),
      body: busy
          ? const Center(child: CircularProgressIndicator())
          : ListView(padding: const EdgeInsets.all(20), children: [
              SectionCard(
                icon: Icons.science_rounded,
                title: 'Option 1: Demonstration',
                child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                  const Text(
                      'Loads 8 SYNTHETIC patients covering mechanical, biological, repair, '
                      'CABG, combined, AF and no-anticoagulation cases. All INR plans in the '
                      'demo use placeholder values that are NOT clinical recommendations.'),
                  const SizedBox(height: 12),
                  FilledButton(onPressed: _loadDemo, child: const Text('Load demo data')),
                ]),
              ),
              SectionCard(
                icon: Icons.local_hospital_rounded,
                title: 'Option 2: Clinic setup',
                child: Column(children: [
                  const Text('Create the first clinician account. Patients are then '
                      'registered by clinic staff.'),
                  const SizedBox(height: 12),
                  TextField(
                      controller: idCtl,
                      decoration: const InputDecoration(labelText: 'Staff ID')),
                  const SizedBox(height: 10),
                  TextField(
                      controller: nameCtl,
                      decoration: const InputDecoration(labelText: 'Full name')),
                  const SizedBox(height: 10),
                  TextField(
                      controller: pinCtl,
                      obscureText: true,
                      keyboardType: TextInputType.number,
                      maxLength: 6,
                      decoration: const InputDecoration(labelText: 'PIN (4-6 digits)')),
                  FilledButton(
                      onPressed: _createClinician,
                      child: const Text('Create clinician account')),
                ]),
              ),
            ]),
    );
  }
}

// ---------------------------------------------------------------------------
// Login
// ---------------------------------------------------------------------------

class LoginScreen extends StatefulWidget {
  const LoginScreen({super.key});
  @override
  State<LoginScreen> createState() => _LoginScreenState();
}

class _LoginScreenState extends State<LoginScreen> {
  UserRole role = UserRole.patient;
  bool staffAdmin = false; // server mode: administrator account
  final idCtl = TextEditingController();
  final pinCtl = TextEditingController();
  final totpCtl = TextEditingController();
  bool busy = false;
  String? error;
  bool demo = false;

  @override
  void initState() {
    super.initState();
    secureStorage.read(key: 'demo_loaded').then((v) {
      if (mounted) setState(() => demo = v == 'true');
    });
    WidgetsBinding.instance.addPostFrameCallback((_) {
      final s = AppScope.read(context);
      if (s.consumeTimedOut) showSnack(context, s.t.get('lock.timeout'));
    });
  }

  Future<void> _login() async {
    final s = AppScope.read(context);
    final t = s.t;
    setState(() {
      busy = true;
      error = null;
    });
    final effectiveRole = (role == UserRole.clinician && staffAdmin) ? UserRole.admin : role;
    final totp = totpCtl.text.trim();
    final r = await s.repo.login(effectiveRole, idCtl.text, pinCtl.text, totpCode: totp.isEmpty ? null : totp);
    if (!mounted) return;
    if (r.session != null) {
      pinCtl.clear();
      totpCtl.clear();
      await s.signIn(r.session!);
      return;
    }
    var msg = '';
    switch (r.error!) {
      case LoginError.unknownUser:
        msg = t.get('login.err.unknownUser');
        break;
      case LoginError.wrongPin:
        msg = t.get('login.err.wrongPin', {'n': '${r.remainingAttempts ?? 0}'});
        break;
      case LoginError.locked:
        final lu = r.lockedUntil;
        msg = t.get('login.err.locked', {
          'time': lu == null
              ? ''
              : '${lu.hour.toString().padLeft(2, '0')}:${lu.minute.toString().padLeft(2, '0')}'
        });
        break;
      case LoginError.inactive:
        msg = t.get('login.err.inactive');
        break;
      case LoginError.caregiverNotAuthorised:
        msg = t.get('login.err.caregiverNotAuthorised');
        break;
      case LoginError.notActivated:
        msg = t.get('login.err.notActivated');
        break;
      case LoginError.totpRequired:
        msg = t.get('login.err.totpRequired');
        break;
      case LoginError.network:
        msg = t.get('login.err.network');
        break;
      case LoginError.serverError:
        msg = t.get('common.error');
        break;
    }
    setState(() {
      busy = false;
      error = msg;
    });
  }

  @override
  Widget build(BuildContext context) {
    final s = AppScope.of(context);
    final t = s.t;
    final server = s.isServerMode;
    final isStaff = role == UserRole.clinician;
    return Scaffold(
      appBar: AppBar(
        title: Text(t.get('app.name')),
        actions: [
          PopupMenuButton<AppLanguage>(
            icon: const Icon(Icons.translate_rounded),
            onSelected: (l) => s.setLanguage(l, persistToPatient: false),
            itemBuilder: (_) => AppLanguage.values
                .map((l) => PopupMenuItem(value: l, child: Text(l.nativeName)))
                .toList(),
          ),
        ],
      ),
      body: ListView(padding: const EdgeInsets.all(20), children: [
        Text(t.get('app.tagline'),
            style: const TextStyle(color: CC.teal, fontWeight: FontWeight.w600)),
        const SizedBox(height: 16),
        SegmentedButton<UserRole>(
          segments: [
            ButtonSegment(value: UserRole.patient, label: Text(t.get('login.patient'))),
            ButtonSegment(value: UserRole.caregiver, label: Text(t.get('login.caregiver'))),
            ButtonSegment(value: UserRole.clinician, label: Text(t.get('login.clinician'))),
          ],
          selected: {role},
          onSelectionChanged: (v) => setState(() => role = v.first),
        ),
        const SizedBox(height: 18),
        TextField(
          controller: idCtl,
          keyboardType: isStaff || server ? TextInputType.text : TextInputType.phone,
          style: const TextStyle(fontSize: 20),
          decoration: InputDecoration(
            labelText: isStaff
                ? t.get('login.staffId')
                : (server ? t.get('login.mobileOrId') : t.get('login.mobile')),
            prefixIcon: Icon(
                role == UserRole.clinician ? Icons.badge_rounded : Icons.phone_android_rounded),
          ),
        ),
        const SizedBox(height: 14),
        TextField(
          controller: pinCtl,
          obscureText: true,
          keyboardType: isStaff && server ? TextInputType.visiblePassword : TextInputType.number,
          maxLength: isStaff && server ? 128 : 6,
          style: TextStyle(fontSize: 22, letterSpacing: isStaff && server ? 1 : 8),
          decoration: InputDecoration(
              labelText: isStaff && server ? t.get('login.password') : t.get('login.pin'),
              prefixIcon: const Icon(Icons.lock_rounded)),
          onSubmitted: (_) => _login(),
        ),
        if (isStaff && server) ...[
          TextField(
            controller: totpCtl,
            keyboardType: TextInputType.number,
            maxLength: 6,
            decoration: InputDecoration(
                labelText: t.get('login.totp'), prefixIcon: const Icon(Icons.security_rounded)),
          ),
          CheckboxListTile(
            contentPadding: EdgeInsets.zero,
            value: staffAdmin,
            onChanged: (v) => setState(() => staffAdmin = v ?? false),
            title: Text(t.get('login.adminAccount')),
            controlAffinity: ListTileControlAffinity.leading,
          ),
        ],
        if (error != null)
          Padding(
            padding: const EdgeInsets.only(bottom: 10),
            child: Text(error!, style: const TextStyle(color: CC.red, fontSize: 16)),
          ),
        FilledButton(
          onPressed: busy ? null : _login,
          child: busy
              ? const SizedBox(
                  height: 24, width: 24, child: CircularProgressIndicator(strokeWidth: 3))
              : Text(t.get('login.button')),
        ),
        const SizedBox(height: 12),
        if (server)
          OutlinedButton.icon(
            icon: const Icon(Icons.key_rounded),
            label: Text(t.get('login.activate')),
            onPressed: () => Navigator.push(
                context,
                MaterialPageRoute(
                    builder: (_) => ActivationScreen(
                        role: (role == UserRole.clinician && staffAdmin) ? UserRole.admin : role))),
          ),
        const SizedBox(height: 8),
        Text(t.get('login.forgotPin'), style: const TextStyle(color: CC.muted)),
        if (server)
          Padding(
            padding: const EdgeInsets.only(top: 6),
            child: Text(t.get('setup.connectedTo', {'url': Uri.tryParse(s.apiUrl)?.host ?? s.apiUrl}),
                style: const TextStyle(fontSize: 12, color: CC.muted)),
          ),
        const SizedBox(height: 20),
        EmergencyCard(t),
        if (demo && !server) ...[
          const SizedBox(height: 12),
          ExpansionTile(
            title: Text(t.get('login.demo')),
            children: [
              ListTile(
                title: const Text('Clinician'),
                subtitle: const Text('Staff ID $kDemoClinicianId  PIN $kDemoClinicianPin'),
                onTap: () => setState(() {
                  role = UserRole.clinician;
                  idCtl.text = kDemoClinicianId;
                }),
              ),
              ListTile(
                title: const Text('Caregiver of patient 2'),
                subtitle:
                    const Text('Mobile $kDemoCaregiverMobile  PIN $kDemoCaregiverPin'),
                onTap: () => setState(() {
                  role = UserRole.caregiver;
                  idCtl.text = kDemoCaregiverMobile;
                }),
              ),
              for (final p in kDemoPatients)
                ListTile(
                  title: Text(p.label),
                  subtitle: Text('Mobile ${p.mobile}  PIN $kDemoPatientPin'),
                  onTap: () => setState(() {
                    role = UserRole.patient;
                    idCtl.text = p.mobile;
                  }),
                ),
            ],
          ),
        ],
      ]),
    );
  }
}


// ---------------------------------------------------------------------------
// First run: choose the clinic server (production) or demo mode
// ---------------------------------------------------------------------------

class BackendChoiceScreen extends StatefulWidget {
  const BackendChoiceScreen({super.key});
  @override
  State<BackendChoiceScreen> createState() => _BackendChoiceScreenState();
}

class _BackendChoiceScreenState extends State<BackendChoiceScreen> {
  final urlCtl = TextEditingController(text: ServerConfig.buildTimeUrl);
  bool busy = false;
  String? message;
  bool ok = false;

  String get _url {
    var u = urlCtl.text.trim();
    if (u.isNotEmpty && !u.contains('/api/')) u = '${u.replaceAll(RegExp(r'/+$'), '')}/api/v1';
    return u;
  }

  Future<void> _test() async {
    final t = AppScope.read(context).t;
    if (!isAllowedServerUrl(_url, debug: kDebugMode)) {
      setState(() => message = t.get('setup.httpsOnly'));
      return;
    }
    setState(() {
      busy = true;
      message = null;
    });
    try {
      await ApiClient(_url, timeout: const Duration(seconds: 10)).get('/health');
      setState(() {
        ok = true;
        message = t.get('setup.reachable');
      });
    } catch (_) {
      setState(() {
        ok = false;
        message = t.get('setup.unreachable');
      });
    } finally {
      if (mounted) setState(() => busy = false);
    }
  }

  Future<void> _useServer() async {
    final s = AppScope.read(context);
    try {
      await s.useBackend(BackendMode.server, apiUrl: _url);
    } catch (e) {
      setState(() => message = s.t.get('setup.httpsOnly'));
    }
  }

  @override
  Widget build(BuildContext context) {
    final s = AppScope.of(context);
    final t = s.t;
    return Scaffold(
      appBar: AppBar(
        title: Text(t.get('app.name')),
        actions: [
          PopupMenuButton<AppLanguage>(
            icon: const Icon(Icons.translate_rounded),
            onSelected: (l) => s.setLanguage(l, persistToPatient: false),
            itemBuilder: (_) => AppLanguage.values
                .map((l) => PopupMenuItem(value: l, child: Text(l.nativeName)))
                .toList(),
          ),
        ],
      ),
      body: ListView(padding: const EdgeInsets.all(20), children: [
        Text(t.get('setup.title'),
            style: Theme.of(context).textTheme.headlineSmall?.copyWith(color: CC.navy, fontWeight: FontWeight.w800)),
        const SizedBox(height: 12),
        SectionCard(
          icon: Icons.local_hospital_rounded,
          title: t.get('setup.server.title'),
          child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
            Text(t.get('setup.server.body')),
            const SizedBox(height: 12),
            TextField(
              controller: urlCtl,
              keyboardType: TextInputType.url,
              autocorrect: false,
              decoration: InputDecoration(labelText: t.get('setup.server.url'), hintText: 'https://'),
              onChanged: (_) => setState(() => ok = false),
            ),
            if (message != null)
              Padding(
                padding: const EdgeInsets.only(top: 8),
                child: Text(message!, style: TextStyle(color: ok ? CC.okGreen : CC.red)),
              ),
            const SizedBox(height: 10),
            OutlinedButton(onPressed: busy ? null : _test, child: Text(t.get('setup.test'))),
            const SizedBox(height: 8),
            FilledButton(onPressed: ok && !busy ? _useServer : null, child: Text(t.get('setup.connect'))),
          ]),
        ),
        SectionCard(
          icon: Icons.science_rounded,
          title: t.get('setup.demo.title'),
          child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
            Text(t.get('setup.demo.body')),
            const SizedBox(height: 10),
            OutlinedButton(
                onPressed: () => s.useBackend(BackendMode.demo), child: Text(t.get('setup.demo.button'))),
          ]),
        ),
      ]),
    );
  }
}

// ---------------------------------------------------------------------------
// Account activation with the one-time code issued by the clinic
// ---------------------------------------------------------------------------

class ActivationScreen extends StatefulWidget {
  const ActivationScreen({super.key, required this.role});
  final UserRole role;
  @override
  State<ActivationScreen> createState() => _ActivationScreenState();
}

class _ActivationScreenState extends State<ActivationScreen> {
  final idCtl = TextEditingController();
  final codeCtl = TextEditingController();
  final secretCtl = TextEditingController();
  final confirmCtl = TextEditingController();
  final totpCtl = TextEditingController();
  String? totpSecret;
  String? error;
  bool busy = false;

  bool get isStaff => widget.role == UserRole.clinician || widget.role == UserRole.admin;

  Future<void> _submit() async {
    final s = AppScope.read(context);
    final t = s.t;
    if (secretCtl.text != confirmCtl.text) {
      setState(() => error = t.get('activate.mismatch'));
      return;
    }
    setState(() {
      busy = true;
      error = null;
    });
    final r = await s.repo.activate(widget.role, idCtl.text, codeCtl.text, secretCtl.text,
        totpCode: totpSecret == null ? null : totpCtl.text.trim());
    if (!mounted) return;
    setState(() => busy = false);
    if (r.needsTotp) {
      setState(() => totpSecret = r.totpSecret);
      return;
    }
    if (r.loginOk) {
      showSnack(context, t.get('activate.done'));
      Navigator.pop(context);
      return;
    }
    setState(() => error = switch (r.error) {
          ActivationError.invalidCode => t.get('activate.err.code'),
          ActivationError.weakSecret => '${isStaff ? t.get('activate.err.password') : t.get('pin.err.weak')} ${r.problems.join(' ')}',
          ActivationError.totpInvalid => t.get('activate.err.totp'),
          ActivationError.network => t.get('login.err.network'),
          _ => t.get('common.error'),
        });
  }

  @override
  Widget build(BuildContext context) {
    final t = AppScope.of(context).t;
    return Scaffold(
      appBar: AppBar(title: Text(t.get('login.activate'))),
      body: ListView(padding: const EdgeInsets.all(20), children: [
        Text(t.get('activate.intro')),
        const SizedBox(height: 14),
        TextField(
            controller: idCtl,
            decoration: InputDecoration(labelText: isStaff ? t.get('login.staffId') : t.get('login.mobileOrId'))),
        const SizedBox(height: 10),
        TextField(
            controller: codeCtl,
            textCapitalization: TextCapitalization.characters,
            decoration: InputDecoration(labelText: t.get('activate.code'), hintText: 'ABCDE-12345')),
        const SizedBox(height: 10),
        TextField(
            controller: secretCtl,
            obscureText: true,
            keyboardType: isStaff ? TextInputType.visiblePassword : TextInputType.number,
            maxLength: isStaff ? 128 : 6,
            decoration: InputDecoration(labelText: isStaff ? t.get('activate.newPassword') : t.get('activate.newPin'))),
        TextField(
            controller: confirmCtl,
            obscureText: true,
            keyboardType: isStaff ? TextInputType.visiblePassword : TextInputType.number,
            maxLength: isStaff ? 128 : 6,
            decoration: InputDecoration(labelText: t.get('activate.confirm'))),
        if (totpSecret != null) ...[
          SectionCard(
            icon: Icons.security_rounded,
            title: t.get('activate.totpTitle'),
            child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
              Text(t.get('activate.totpBody')),
              const SizedBox(height: 8),
              SelectableText(totpSecret!,
                  style: const TextStyle(fontSize: 18, fontWeight: FontWeight.w700, letterSpacing: 2)),
              TextButton.icon(
                icon: const Icon(Icons.copy_rounded),
                label: Text(t.get('activate.copy')),
                onPressed: () => Clipboard.setData(ClipboardData(text: totpSecret!)),
              ),
              TextField(
                  controller: totpCtl,
                  keyboardType: TextInputType.number,
                  maxLength: 6,
                  decoration: InputDecoration(labelText: t.get('login.totp'))),
            ]),
          ),
        ],
        if (error != null) Text(error!, style: const TextStyle(color: CC.red)),
        const SizedBox(height: 12),
        FilledButton(onPressed: busy ? null : _submit, child: Text(t.get('activate.button'))),
      ]),
    );
  }
}
