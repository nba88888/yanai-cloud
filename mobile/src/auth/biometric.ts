/** Face ID / 指纹快速解锁：只在本机做一次系统级确认，令牌本身仍放在 SecureStore。 */
import * as LocalAuthentication from "expo-local-authentication";
import * as SecureStore from "expo-secure-store";

const KEY = "yanai.biometric_unlock";

export async function biometricCapability(): Promise<{ available: boolean; label: string }> {
  const hasHardware = await LocalAuthentication.hasHardwareAsync();
  const enrolled = hasHardware ? await LocalAuthentication.isEnrolledAsync() : false;
  const types = await LocalAuthentication.supportedAuthenticationTypesAsync();
  const label = types.includes(LocalAuthentication.AuthenticationType.FACIAL_RECOGNITION)
    ? "面容 ID"
    : types.includes(LocalAuthentication.AuthenticationType.FINGERPRINT)
      ? "指纹"
      : "生物识别";
  return { available: hasHardware && enrolled, label };
}

export async function isBiometricEnabled(): Promise<boolean> {
  return (await SecureStore.getItemAsync(KEY)) === "1";
}

export async function setBiometricEnabled(enabled: boolean): Promise<void> {
  if (enabled) await SecureStore.setItemAsync(KEY, "1");
  else await SecureStore.deleteItemAsync(KEY);
}

/** 返回 true 才允许进入主界面；取消或失败都不放行。 */
export async function unlockWithBiometrics(prompt = "解锁盐AI"): Promise<boolean> {
  const result = await LocalAuthentication.authenticateAsync({
    promptMessage: prompt,
    cancelLabel: "改用其他方式",
    fallbackLabel: "使用设备密码",
    disableDeviceFallback: false,
  });
  return result.success === true;
}
