import { createContext, useContext, useMemo, useState } from "react";
import {
  ActivityIndicator,
  Platform,
  Pressable,
  ScrollView,
  StyleSheet,
  Switch,
  Text as NativeText,
  TextInput,
  type TextProps,
  View,
} from "react-native";
import * as ImagePicker from "expo-image-picker";
import * as Location from "expo-location";
import {
  RecordingPresets,
  requestRecordingPermissionsAsync,
  useAudioRecorder,
} from "expo-audio";
import type { Coordinates, Locale, ReportStatus } from "./workflow";
import { buildLocationEvidence, parseCoordinateInput, statusMessage } from "./workflow";
import { collectDeviceSignals, submitEncryptedReport } from "./security";
import { t, type MobileMessage } from "./i18n";

type Screen = "onboarding" | "home" | "types" | "location" | "details" | "status";

const incidentTypes = [
  { id: "medical", icon: "✚", en: "Medical emergency", bg: "Спешен медицински случай" },
  { id: "fire", icon: "♨", en: "Fire or smoke", bg: "Пожар или дим" },
  { id: "traffic", icon: "⚠", en: "Road incident", bg: "Пътен инцидент" },
  { id: "other", icon: "●", en: "Other emergency", bg: "Друг спешен случай" },
] as const;

const initialStatus: ReportStatus = "received";
const FontScaleContext = createContext(1);

function Text(props: TextProps) {
  const scale = useContext(FontScaleContext);
  const flattened = StyleSheet.flatten(props.style);
  const style = flattened
    ? {
        ...flattened,
        fontSize: (flattened.fontSize ?? 14) * scale,
        lineHeight: flattened.lineHeight == null ? undefined : flattened.lineHeight * scale,
      }
    : undefined;
  return (
    <NativeText
      {...props}
      allowFontScaling={props.allowFontScaling ?? true}
      style={style}
    />
  );
}

function formatCoordinates(value: Coordinates | null): string {
  return value
    ? `${value.latitude.toFixed(5)}, ${value.longitude.toFixed(5)}`
    : "";
}

function PrimaryButton({
  label,
  onPress,
  secondary = false,
  disabled = false,
  large = false,
}: {
  label: string;
  onPress: () => void;
  secondary?: boolean;
  disabled?: boolean;
  large?: boolean;
}) {
  return (
    <Pressable
      accessibilityRole="button"
      accessibilityLabel={label}
      disabled={disabled}
      onPress={onPress}
      style={({ pressed }) => [
        styles.button,
        secondary && styles.secondaryButton,
        large && styles.largeButton,
        disabled && styles.disabledButton,
        pressed && !disabled && styles.pressedButton,
      ]}
    >
      <Text
        allowFontScaling
        style={[styles.buttonText, secondary && styles.secondaryButtonText, large && styles.largeButtonText]}
      >
        {label}
      </Text>
    </Pressable>
  );
}

function PositionCard({
  title,
  position,
  empty,
  accuracyLabel,
}: {
  title: string;
  position: Coordinates | null;
  empty: string;
  accuracyLabel: string;
}) {
  return (
    <View
      accessible
      accessibilityRole="summary"
      accessibilityLabel={`${title}: ${position ? formatCoordinates(position) : empty}`}
      style={styles.positionCard}
    >
      <Text allowFontScaling style={styles.cardLabel}>{title}</Text>
      <Text allowFontScaling style={styles.positionValue}>
        {position ? formatCoordinates(position) : empty}
      </Text>
      {position?.accuracy != null && (
        <Text allowFontScaling style={styles.helperText}>
          {accuracyLabel}: ±{Math.round(position.accuracy)} m
        </Text>
      )}
    </View>
  );
}

function FieldLabel({ children }: { children: string }) {
  return <Text allowFontScaling style={styles.fieldLabel}>{children}</Text>;
}

export function App() {
  const [locale, setLocale] = useState<Locale>(
    typeof navigator !== "undefined" &&
      typeof navigator.language === "string" &&
      navigator.language.toLowerCase().startsWith("bg")
      ? "bg"
      : "en",
  );
  const [screen, setScreen] = useState<Screen>("onboarding");
  const [fontScale, setFontScale] = useState(1);
  const [phone, setPhone] = useState("");
  const [otp, setOtp] = useState("");
  const [codeRequested, setCodeRequested] = useState(false);
  const [reporter, setReporter] = useState<"anonymous" | "phone">("anonymous");
  const [incidentType, setIncidentType] = useState<string | null>(null);
  const [reportElsewhere, setReportElsewhere] = useState(false);
  const [detected, setDetected] = useState<Coordinates | null>(null);
  const [reported, setReported] = useState<Coordinates | null>(null);
  const [pinInput, setPinInput] = useState("");
  const [description, setDescription] = useState("");
  const [textOnly, setTextOnly] = useState(false);
  const [photoUri, setPhotoUri] = useState<string | null>(null);
  const [voiceUri, setVoiceUri] = useState<string | null>(null);
  const [isRecording, setIsRecording] = useState(false);
  const [isSending, setIsSending] = useState(false);
  const [error, setError] = useState("");
  const [demoMode, setDemoMode] = useState(!process.env.EXPO_PUBLIC_API_URL);
  const [signalId, setSignalId] = useState("");
  const [demoArtifact, setDemoArtifact] = useState<{ encrypted: object; signature: object } | null>(null);
  const [status, setStatus] = useState<ReportStatus>(initialStatus);
  const [deviceSignals, setDeviceSignals] = useState<Awaited<ReturnType<typeof collectDeviceSignals>> | null>(null);
  const audioRecorder = useAudioRecorder({
    ...RecordingPresets.LOW_QUALITY,
    isMeteringEnabled: false,
  });

  const copy = (key: MobileMessage) => t(locale, key);
  const title = useMemo(() => {
    const titles: Record<Screen, MobileMessage> = {
      onboarding: "onboarding",
      home: "home",
      types: "chooseType",
      location: "location",
      details: "details",
      status: "status",
    };
    return copy(titles[screen]);
  }, [screen, locale]);

  const locate = async () => {
    setError("");
    try {
      const permission = await Location.requestForegroundPermissionsAsync();
      if (!permission.granted) {
        setDetected(null);
        setReported(null);
        setError(copy("locationError"));
        return;
      }
      const position = await Location.getCurrentPositionAsync({
        accuracy: Location.Accuracy.Balanced,
      });
      const next: Coordinates = {
        latitude: position.coords.latitude,
        longitude: position.coords.longitude,
        accuracy: position.coords.accuracy,
      };
      setDetected(next);
      setReported(reportElsewhere ? null : next);
      setDeviceSignals(await collectDeviceSignals({
        accuracy: position.coords.accuracy,
        mocked: position.mocked ?? null,
      }));
    } catch {
      setDetected(null);
      setReported(null);
      setError(copy("locationError"));
    }
  };

  const beginReport = (elsewhere: boolean) => {
    setReportElsewhere(elsewhere);
    setIncidentType(null);
    setDescription("");
    setTextOnly(false);
    setPhotoUri(null);
    setVoiceUri(null);
    setPinInput("");
    setDeviceSignals(null);
    setError("");
    setScreen("types");
  };

  const chooseType = async (value: string) => {
    setIncidentType(value);
    setScreen("location");
    await locate();
  };

  const setPin = () => {
    const position = parseCoordinateInput(pinInput);
    if (!position) {
      setError(copy("invalidPin"));
      return;
    }
    setReported(position);
    setError("");
  };

  const addPhoto = async () => {
    setError("");
    try {
      const permission = await ImagePicker.requestMediaLibraryPermissionsAsync();
      if (!permission.granted) {
        setError(copy("photoError"));
        return;
      }
      const result = await ImagePicker.launchImageLibraryAsync({
        mediaTypes: ["images"],
        allowsEditing: true,
        quality: 0.45,
      });
      if (!result.canceled && result.assets[0]) {
        setPhotoUri(result.assets[0].uri);
      }
    } catch {
      setError(copy("photoError"));
    }
  };

  const toggleRecording = async () => {
    setError("");
    try {
      if (isRecording) {
        await audioRecorder.stop();
        setVoiceUri(audioRecorder.uri ?? null);
        setIsRecording(false);
        return;
      }
      const permission = await requestRecordingPermissionsAsync();
      if (!permission.granted) {
        setError(copy("audioError"));
        return;
      }
      await audioRecorder.prepareToRecordAsync();
      audioRecorder.recordForDuration(15);
      setIsRecording(true);
    } catch {
      setIsRecording(false);
      setError(copy("audioError"));
    }
  };

  const sendReport = async () => {
    if (!incidentType) return;
    setIsSending(true);
    setError("");
    try {
      const freshSignals = deviceSignals ?? await collectDeviceSignals({
        accuracy: detected?.accuracy ?? null,
        mocked: null,
      });
      const content = {
        incident_type: incidentType,
        reporter_type: reporter,
        text_only: textOnly,
        description: description.trim() || null,
        ...buildLocationEvidence(detected, reported),
        photo_uri: photoUri,
        voice_note_uri: textOnly ? null : voiceUri,
        device_signals: freshSignals,
        client_platform: Platform.OS,
      };
      const response = await submitEncryptedReport(content);
      setSignalId(response.signal_id);
      setDemoArtifact(response.demo_artifact ?? null);
      setStatus("received");
      setDemoMode(response.signal_id.startsWith("demo-"));
      setScreen("status");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : copy("reportError"));
    } finally {
      setIsSending(false);
    }
  };

  const renderTopBar = () => (
    <View style={styles.topBar}>
      <Text accessibilityRole="header" allowFontScaling style={styles.brand}>{copy("app")}</Text>
      <View style={styles.topBarControls}>
        <Pressable
          accessibilityRole="button"
          accessibilityLabel={`${copy("language")}: ${copy(locale === "en" ? "bulgarian" : "english")}`}
          onPress={() => setLocale(locale === "en" ? "bg" : "en")}
          style={styles.languageButton}
        >
          <Text allowFontScaling style={styles.languageText}>{locale === "en" ? "БГ" : "EN"}</Text>
        </Pressable>
        <Pressable
          accessibilityRole="button"
          accessibilityLabel={copy("decrease")}
          onPress={() => setFontScale((value) => Math.max(0.9, Number((value - 0.1).toFixed(1))))}
          style={styles.fontButton}
        >
          <Text allowFontScaling style={styles.fontButtonText}>A−</Text>
        </Pressable>
        <Pressable
          accessibilityRole="button"
          accessibilityLabel={copy("increase")}
          onPress={() => setFontScale((value) => Math.min(1.5, Number((value + 0.1).toFixed(1))))}
          style={styles.fontButton}
        >
          <Text allowFontScaling style={styles.fontButtonText}>A+</Text>
        </Pressable>
      </View>
    </View>
  );

  const renderOnboarding = () => (
    <View style={styles.panel}>
      <Text accessibilityRole="header" allowFontScaling style={styles.heroTitle}>{copy("onboarding")}</Text>
      {!codeRequested ? (
        <>
          <FieldLabel>{copy("phone")}</FieldLabel>
          <TextInput
            accessibilityLabel={copy("phone")}
            autoComplete="tel"
            keyboardType="phone-pad"
            onChangeText={setPhone}
            style={[styles.input, { fontSize: 17 * fontScale }]}
            value={phone}
          />
          {error ? <Text accessibilityRole="alert" style={styles.errorText}>{error}</Text> : null}
          <PrimaryButton
            label={copy("sendCode")}
            onPress={() => {
              if (!phone.trim()) {
                setError(copy("phoneRequired"));
                return;
              }
              setReporter("phone");
              setCodeRequested(true);
              setError("");
            }}
          />
          <Text allowFontScaling style={styles.demoNote}>{copy("demoOtp")}</Text>
        </>
      ) : (
        <>
          <FieldLabel>{copy("code")}</FieldLabel>
          <TextInput
            accessibilityLabel={copy("code")}
            autoComplete="one-time-code"
            keyboardType="number-pad"
            maxLength={6}
            onChangeText={setOtp}
            style={[styles.input, { fontSize: 17 * fontScale }]}
            value={otp}
          />
          <Text allowFontScaling style={styles.demoNote}>{copy("demoOtp")}</Text>
          {error ? <Text accessibilityRole="alert" style={styles.errorText}>{error}</Text> : null}
          <PrimaryButton
            label={copy("verify")}
            onPress={() => {
              if (otp !== "123456") {
                setError(copy("invalidCode"));
                return;
              }
              setError("");
              setScreen("home");
            }}
          />
        </>
      )}
      <PrimaryButton
        label={copy("continueAnonymously")}
        onPress={() => {
          setReporter("anonymous");
          setScreen("home");
        }}
        secondary
      />
    </View>
  );

  const renderHome = () => (
    <View style={styles.panel}>
      <Text accessibilityRole="header" allowFontScaling style={styles.heroTitle}>{copy("home")}</Text>
      <Text allowFontScaling style={styles.intro}>{copy("homeIntro")}</Text>
      <View style={styles.reportAction}>
        <PrimaryButton
          large
          label={`🚨  ${copy("reportEmergency")}`}
          onPress={() => beginReport(false)}
        />
      </View>
      <PrimaryButton
        label={`📍  ${copy("anotherPlace")}`}
        onPress={() => beginReport(true)}
        secondary
      />
      <PrimaryButton
        label={`◷  ${copy("checkStatus")}`}
        onPress={() => setScreen("status")}
        secondary
      />
      <View style={styles.identityTag}>
        <Text allowFontScaling style={styles.identityText}>
          {copy("callerType")}: {reporter === "anonymous" ? copy("anonymousReporter") : copy("signedIn")}
        </Text>
      </View>
    </View>
  );

  const renderTypes = () => (
    <View style={styles.panel}>
      <Text accessibilityRole="header" allowFontScaling style={styles.heroTitle}>{copy("chooseType")}</Text>
      <View style={styles.typeGrid}>
        {incidentTypes.map((incident) => {
          const label = locale === "en" ? incident.en : incident.bg;
          return (
            <Pressable
              key={incident.id}
              accessibilityRole="radio"
              accessibilityState={{ checked: incidentType === incident.id }}
              aria-checked={incidentType === incident.id}
              accessibilityLabel={label}
              onPress={() => void chooseType(incident.id)}
              style={({ pressed }) => [
                styles.typeCard,
                incidentType === incident.id && styles.selectedTypeCard,
                pressed && styles.pressedButton,
              ]}
            >
              <Text accessible={false} style={styles.typeIcon}>{incident.icon}</Text>
              <Text allowFontScaling style={styles.typeLabel}>{label}</Text>
            </Pressable>
          );
        })}
      </View>
      <PrimaryButton label={copy("back")} onPress={() => setScreen("home")} secondary />
    </View>
  );

  const renderLocation = () => (
    <View style={styles.panel}>
      <Text accessibilityRole="header" allowFontScaling style={styles.heroTitle}>{copy("location")}</Text>
      <PositionCard
        title={copy("detectedLocation")}
        position={detected}
        empty={copy("detectedNone")}
        accuracyLabel={copy("accuracy")}
      />
      <PositionCard
        title={copy("reportedLocation")}
        position={reported}
        empty={copy("detectedNone")}
        accuracyLabel={copy("accuracy")}
      />
      {error ? <Text accessibilityRole="alert" style={styles.errorText}>{error}</Text> : null}
      <PrimaryButton label={copy("useDetected")} onPress={() => setReported(detected)} secondary disabled={!detected} />
      <FieldLabel>{copy("pinPrompt")}</FieldLabel>
      <TextInput
        accessibilityLabel={copy("pinPrompt")}
        autoCapitalize="none"
        keyboardType="numbers-and-punctuation"
        onChangeText={setPinInput}
        placeholder={copy("pinPlaceholder")}
        placeholderTextColor="#667085"
        style={[styles.input, { fontSize: 17 * fontScale }]}
        value={pinInput}
      />
      <PrimaryButton label={copy("dropPin")} onPress={setPin} secondary />
      <Text allowFontScaling style={styles.helperText}>{copy("locationConsent")}</Text>
      <PrimaryButton label={copy("continue")} onPress={() => setScreen("details")} />
      <PrimaryButton label={copy("back")} onPress={() => setScreen("types")} secondary />
    </View>
  );

  const renderDetails = () => (
    <View style={styles.panel}>
      <Text accessibilityRole="header" allowFontScaling style={styles.heroTitle}>{copy("details")}</Text>
      <View style={styles.switchRow}>
        <View style={styles.switchText}>
          <Text allowFontScaling style={styles.fieldLabel}>{copy("textOnly")}</Text>
          <Text allowFontScaling style={styles.helperText}>{copy("textOnlyHelp")}</Text>
        </View>
        <Switch
          accessibilityLabel={copy("textOnly")}
          onValueChange={setTextOnly}
          value={textOnly}
        />
      </View>
      <FieldLabel>{copy("description")}</FieldLabel>
      <TextInput
        accessibilityLabel={copy("description")}
        multiline
        onChangeText={setDescription}
        placeholder={copy("description")}
        placeholderTextColor="#667085"
        style={[styles.input, styles.multiline, { fontSize: 17 * fontScale }]}
        textAlignVertical="top"
        value={description}
      />
      <PrimaryButton label={`📷  ${copy(photoUri ? "removePhoto" : "addPhoto")}`} onPress={() => {
        if (photoUri) setPhotoUri(null);
        else void addPhoto();
      }} secondary />
      {photoUri ? <Text accessibilityRole="text" style={styles.helperText}>{copy("selectedPhoto")}</Text> : null}
      {!textOnly && (
        <>
          <PrimaryButton
            label={isRecording ? copy("stopRecording") : `🎙  ${copy("addVoice")}`}
            onPress={() => void toggleRecording()}
            secondary
          />
          {voiceUri ? <Text accessibilityRole="text" style={styles.helperText}>{copy("voiceAdded")}</Text> : null}
          {!voiceUri && !isRecording ? <Text allowFontScaling style={styles.helperText}>{copy("noVoice")}</Text> : null}
        </>
      )}
      <View style={styles.devicePanel}>
        <Text accessibilityRole="header" allowFontScaling style={styles.cardLabel}>{copy("accuracy")}</Text>
        <DeviceSignalRow label={copy("accuracy")} value={deviceSignals?.gps_accuracy_m == null
          ? copy("unavailable")
          : `±${Math.round(deviceSignals.gps_accuracy_m)} m`} />
        <DeviceSignalRow label={copy("mockLocation")} value={deviceSignals?.mock_location == null
          ? copy("unavailable")
          : deviceSignals.mock_location ? copy("yes") : copy("no")} />
        <DeviceSignalRow label={copy("cellInfo")} value={deviceSignals?.android_cell_info
          ? copy("yes")
          : copy("unavailable")} />
        <DeviceSignalRow label={copy("integrity")} value={deviceSignals?.integrity_provider
          ? deviceSignals.integrity_provider
          : copy("unavailable")} />
      </View>
      {error ? <Text accessibilityRole="alert" style={styles.errorText}>{error}</Text> : null}
      <PrimaryButton
        label={isSending ? copy("sending") : copy("sendReport")}
        disabled={isSending}
        onPress={() => void sendReport()}
      />
      {isSending ? <ActivityIndicator accessibilityLabel={copy("sending")} color="#075b50" /> : null}
      <PrimaryButton label={copy("back")} onPress={() => setScreen("location")} secondary />
    </View>
  );

  const renderStatus = () => (
    <View style={styles.panel}>
      <Text accessibilityRole="header" allowFontScaling style={styles.heroTitle}>{copy("status")}</Text>
      {signalId ? (
        <>
          <View
            accessible
            accessibilityRole="summary"
            accessibilityLabel={`${statusMessage(status, locale)}. ${copy("signalId")}: ${signalId}`}
            style={styles.statusCard}
          >
            <Text accessible={false} style={styles.statusIcon}>✓</Text>
            <Text accessibilityRole="header" allowFontScaling style={styles.statusText}>
              {statusMessage(status, locale)}
            </Text>
            <Text allowFontScaling style={styles.helperText}>{copy("signalId")}: {signalId}</Text>
          </View>
          {demoMode && demoArtifact ? (
            <Text accessibilityRole="text" allowFontScaling style={styles.demoNote}>
              {copy("demoStatus")}
            </Text>
          ) : null}
        </>
      ) : (
        <Text allowFontScaling style={styles.intro}>{copy("noReports")}</Text>
      )}
      <PrimaryButton label={copy("returnHome")} onPress={() => setScreen("home")} />
    </View>
  );

  const page = {
    onboarding: renderOnboarding,
    home: renderHome,
    types: renderTypes,
    location: renderLocation,
    details: renderDetails,
    status: renderStatus,
  }[screen]();

  return (
    <FontScaleContext.Provider value={fontScale}>
      <View
        accessibilityLabel={copy("screenDemo")}
        style={styles.root}
      >
        {renderTopBar()}
        <ScrollView
          contentContainerStyle={styles.scrollContent}
          keyboardShouldPersistTaps="handled"
        >
          <View style={styles.content} accessibilityLabel={title}>
            {page}
            <Text allowFontScaling style={styles.footer}>{copy("fontSize")}: {Math.round(fontScale * 100)}%</Text>
          </View>
        </ScrollView>
      </View>
    </FontScaleContext.Provider>
  );
}

function DeviceSignalRow({ label, value }: { label: string; value: string }) {
  return (
    <View style={styles.signalRow} accessible accessibilityRole="text" accessibilityLabel={`${label}: ${value}`}>
      <Text allowFontScaling style={styles.signalLabel}>{label}</Text>
      <Text allowFontScaling style={styles.signalValue}>{value}</Text>
    </View>
  );
}

const styles = StyleSheet.create({
  root: {
    flex: 1,
    minHeight: "100%",
    backgroundColor: "#f4f7f6",
  },
  topBar: {
    width: "100%",
    maxWidth: 760,
    alignSelf: "center",
    minHeight: 64,
    paddingHorizontal: 20,
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
    borderBottomWidth: 1,
    borderBottomColor: "#d7e1df",
  },
  brand: {
    color: "#123b36",
    fontSize: 21,
    fontWeight: "800",
  },
  topBarControls: {
    flexDirection: "row",
    alignItems: "center",
    gap: 8,
  },
  languageButton: {
    borderRadius: 10,
    minWidth: 46,
    minHeight: 44,
    justifyContent: "center",
    alignItems: "center",
    backgroundColor: "#e5efed",
  },
  languageText: { color: "#123b36", fontSize: 16, fontWeight: "700" },
  fontButton: {
    borderWidth: 1,
    borderColor: "#607d78",
    borderRadius: 10,
    minWidth: 44,
    minHeight: 44,
    justifyContent: "center",
    alignItems: "center",
    backgroundColor: "#ffffff",
  },
  fontButtonText: { color: "#123b36", fontSize: 16, fontWeight: "700" },
  scrollContent: { flexGrow: 1, paddingBottom: 32 },
  content: {
    width: "100%",
    maxWidth: 680,
    alignSelf: "center",
    padding: 20,
  },
  panel: {
    width: "100%",
    gap: 14,
    backgroundColor: "#ffffff",
    borderColor: "#d7e1df",
    borderWidth: 1,
    borderRadius: 22,
    padding: 22,
    shadowColor: "#193c36",
    shadowOpacity: 0.06,
    shadowRadius: 18,
    shadowOffset: { width: 0, height: 6 },
  },
  heroTitle: {
    color: "#123b36",
    fontSize: 28,
    lineHeight: 36,
    fontWeight: "800",
    marginBottom: 4,
  },
  intro: { color: "#344c48", fontSize: 17, lineHeight: 25 },
  button: {
    minHeight: 54,
    paddingVertical: 13,
    paddingHorizontal: 16,
    borderRadius: 14,
    alignItems: "center",
    justifyContent: "center",
    backgroundColor: "#075b50",
    borderWidth: 2,
    borderColor: "#075b50",
  },
  largeButton: { minHeight: 88, borderRadius: 18, paddingHorizontal: 20 },
  buttonText: { color: "#ffffff", fontWeight: "700", fontSize: 17, textAlign: "center" },
  largeButtonText: { fontSize: 22, lineHeight: 29 },
  secondaryButton: { backgroundColor: "#ffffff", borderColor: "#59716c" },
  secondaryButtonText: { color: "#173d37" },
  disabledButton: { opacity: 0.5 },
  pressedButton: { opacity: 0.82 },
  reportAction: { marginVertical: 10 },
  identityTag: {
    padding: 12,
    borderRadius: 12,
    backgroundColor: "#eff5f3",
    alignSelf: "flex-start",
  },
  identityText: { color: "#2b4742", fontSize: 14, fontWeight: "600" },
  fieldLabel: { color: "#213c37", fontSize: 16, lineHeight: 23, fontWeight: "700" },
  input: {
    width: "100%",
    minHeight: 52,
    paddingHorizontal: 14,
    paddingVertical: 12,
    color: "#142f2b",
    backgroundColor: "#ffffff",
    borderColor: "#59716c",
    borderWidth: 1.5,
    borderRadius: 12,
    fontSize: 17,
  },
  multiline: { minHeight: 116 },
  demoNote: {
    padding: 12,
    color: "#493812",
    backgroundColor: "#fff6dc",
    borderRadius: 10,
    fontSize: 14,
    lineHeight: 21,
  },
  errorText: {
    color: "#8e1e1e",
    backgroundColor: "#fff0ef",
    padding: 12,
    borderRadius: 10,
    fontSize: 15,
    lineHeight: 21,
  },
  typeGrid: { gap: 12 },
  typeCard: {
    width: "100%",
    minHeight: 84,
    padding: 16,
    borderWidth: 1.5,
    borderColor: "#728782",
    borderRadius: 16,
    backgroundColor: "#ffffff",
    flexDirection: "row",
    alignItems: "center",
    gap: 16,
  },
  selectedTypeCard: { borderWidth: 3, borderColor: "#075b50", backgroundColor: "#eef8f5" },
  typeIcon: { fontSize: 34, color: "#123b36", width: 44, textAlign: "center" },
  typeLabel: { color: "#1d3833", flex: 1, fontSize: 18, fontWeight: "700" },
  positionCard: {
    padding: 15,
    borderColor: "#cbd8d5",
    borderWidth: 1,
    borderRadius: 14,
    backgroundColor: "#f6f9f8",
    gap: 5,
  },
  cardLabel: { color: "#344e49", fontSize: 14, fontWeight: "700" },
  positionValue: { color: "#132e29", fontSize: 20, fontWeight: "700" },
  helperText: { color: "#425b56", fontSize: 14, lineHeight: 21 },
  switchRow: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
    gap: 12,
    padding: 13,
    borderWidth: 1,
    borderColor: "#cbd8d5",
    borderRadius: 14,
    backgroundColor: "#f6f9f8",
  },
  switchText: { flex: 1, gap: 4 },
  devicePanel: {
    padding: 14,
    gap: 10,
    backgroundColor: "#f6f9f8",
    borderRadius: 14,
    borderWidth: 1,
    borderColor: "#d7e1df",
  },
  signalRow: {
    flexDirection: "row",
    alignItems: "flex-start",
    justifyContent: "space-between",
    gap: 12,
    borderTopColor: "#d7e1df",
    borderTopWidth: 1,
    paddingTop: 8,
  },
  signalLabel: { color: "#344e49", flex: 1, fontSize: 14 },
  signalValue: { color: "#173d37", maxWidth: "45%", textAlign: "right", fontSize: 14, fontWeight: "700" },
  statusCard: {
    minHeight: 160,
    alignItems: "center",
    justifyContent: "center",
    gap: 12,
    padding: 20,
    borderRadius: 18,
    borderWidth: 1,
    borderColor: "#b8d5ce",
    backgroundColor: "#eef8f5",
  },
  statusIcon: {
    width: 52,
    height: 52,
    borderRadius: 26,
    overflow: "hidden",
    textAlign: "center",
    textAlignVertical: "center",
    backgroundColor: "#075b50",
    color: "#ffffff",
    fontSize: 32,
    fontWeight: "800",
  },
  statusText: { color: "#123b36", fontSize: 20, fontWeight: "800", textAlign: "center" },
  footer: { color: "#58706c", fontSize: 13, textAlign: "center", marginTop: 18 },
});
