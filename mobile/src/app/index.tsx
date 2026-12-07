import React, { useState } from 'react';
import {
  StyleSheet,
  Text,
  View,
  TextInput,
  TouchableOpacity,
  KeyboardAvoidingView,
  Platform,
  ScrollView,
  Image,
  ActivityIndicator,
} from 'react-native';
import { Mail, Lock, Eye, EyeOff } from 'lucide-react-native';
import { useRouter } from 'expo-router';
import {
  API_URL,
  clearAccessToken,
  CONNECTION_ERROR_MESSAGE,
  getAuthenticatedHomeRoute,
  restoreAccessToken,
  SERVER_ERROR_MESSAGE,
  SESSION_EXPIRED_MESSAGE,
  setAccessToken,
} from '../constants/api';
import { BRAND_LOGO } from '../constants/brand';

export default function LoginScreen() {
  const router = useRouter();
  const [checkingSession, setCheckingSession] = useState(true);
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [showPassword, setShowPassword] = useState(false);
  const [message, setMessage] = useState({ text: '', type: '' });
  const [loading, setLoading] = useState(false);

  React.useEffect(() => {
    let cancelled = false;

    const checkSession = async () => {
      try {
        const token = await restoreAccessToken();
        if (token) {
          const route = await getAuthenticatedHomeRoute();
          if (!cancelled) router.replace(route as any);
          return;
        }
      } catch (error) {
        console.error('No fue posible restaurar la sesión móvil:', error);
      }

      if (!cancelled) setCheckingSession(false);
    };

    void checkSession();
    return () => {
      cancelled = true;
    };
  }, [router]);

  const handleLogin = async () => {
    setMessage({ text: '', type: '' });

    const userEmail = email.trim();
    const pass = password.trim();

    if (!userEmail) {
      setMessage({ text: 'Ingrese su correo electrónico.', type: 'error' });
      return;
    }

    if (!pass) {
      setMessage({ text: 'Ingrese su contraseña.', type: 'error' });
      return;
    }

    setMessage({ text: 'Validando credenciales...', type: 'warning' });
    setLoading(true);

    const formData = new URLSearchParams();
    formData.append("username", userEmail);
    formData.append("password", pass);

    try {
      const response = await fetch(`${API_URL}/auth/login`, {
        method: "POST",
        headers: {
          "Content-Type": "application/x-www-form-urlencoded"
        },
        body: formData.toString()
      });

      const data = await response.json();

      if (response.ok) {
        await setAccessToken(data.access_token);
        const route = await getAuthenticatedHomeRoute();
        setLoading(false);
        setMessage({ text: 'Bienvenido al sistema.', type: 'success' });
        setTimeout(() => {
          router.replace(route as any);
        }, 1000);
        return;
      }

      setLoading(false);
      if (response.status === 403) {
        setMessage({ text: data.detail, type: 'warning' });
        return;
      }

      if (response.status >= 500) {
        setMessage({ text: 'No fue posible completar la solicitud. Inténtalo de nuevo más tarde.', type: 'error' });
        return;
      }

      setMessage({ text: data.detail || 'Error en las credenciales', type: 'error' });

    } catch (error) {
      await clearAccessToken();
      setLoading(false);
      console.error(error);
      const errorMessage = error instanceof Error ? error.message : '';
      setMessage({
        text: errorMessage === SESSION_EXPIRED_MESSAGE || errorMessage === SERVER_ERROR_MESSAGE
          ? errorMessage
          : CONNECTION_ERROR_MESSAGE,
        type: 'error',
      });
    }
  };

  if (checkingSession) return <View style={styles.container}><ActivityIndicator color="#D8A85B" /></View>;

  return (
    <KeyboardAvoidingView
      behavior={Platform.OS === 'ios' ? 'padding' : 'height'}
      style={styles.container}
    >
      <ScrollView contentContainerStyle={styles.scrollContainer} keyboardShouldPersistTaps="handled">
        <View style={styles.loginCard}>

          {/* Header */}
          <View style={styles.header}>
            <Image
              source={BRAND_LOGO}
              style={styles.logo}
              resizeMode="contain"
              accessibilityLabel="Logo de ServicioContigo"
            />
            <Text style={styles.title}>Bienvenido</Text>
            <Text style={styles.subtitle}>Ingrese sus credenciales para acceder al sistema.</Text>
          </View>

          {/* Form */}
          <View style={styles.formGroup}>
            <Text style={styles.label}>Correo electrónico</Text>
            <View style={styles.inputBox}>
              <Mail color="#B8B1A8" size={20} style={styles.inputIcon} />
              <TextInput
                style={styles.input}
                placeholder="Ingrese su correo electrónico"
                placeholderTextColor="#9C9287"
                value={email}
                onChangeText={setEmail}
                autoCapitalize="none"
                autoComplete="email"
                keyboardType="email-address"
              />
            </View>
          </View>

          <View style={styles.formGroup}>
            <Text style={styles.label}>Contraseña</Text>
            <View style={styles.inputBox}>
              <Lock color="#B8B1A8" size={20} style={styles.inputIcon} />
              <TextInput
                style={[styles.input, { flex: 1 }]}
                placeholder="Ingrese su contraseña"
                placeholderTextColor="#9C9287"
                secureTextEntry={!showPassword}
                value={password}
                onChangeText={setPassword}
              />
              <TouchableOpacity onPress={() => setShowPassword(!showPassword)} style={styles.eyeButton}>
                {showPassword ? (
                  <EyeOff color="#B8B1A8" size={20} />
                ) : (
                  <Eye color="#B8B1A8" size={20} />
                )}
              </TouchableOpacity>
            </View>
          </View>

          {/* Botón */}
          <TouchableOpacity
            style={styles.loginButton}
            onPress={handleLogin}
            disabled={loading}
          >
            {loading ? (
              <ActivityIndicator color="#FFFFFF" />
            ) : (
              <Text style={styles.loginButtonText}>Iniciar sesión</Text>
            )}
          </TouchableOpacity>

          <TouchableOpacity
            style={styles.createAccountButton}
            onPress={() => router.push('/crear-cuenta' as any)}
          >
            <Text style={styles.createAccountText}>Crear cuenta</Text>
          </TouchableOpacity>

          <TouchableOpacity
            style={styles.menuButton}
            onPress={() => router.push('/carta' as any)}
          >
            <Text style={styles.menuButtonText}>Ver la carta</Text>
          </TouchableOpacity>

          {/* Mensajes de Alerta */}
          {message.text ? (
            <View style={[
              styles.messageBox,
              message.type === 'success' && styles.successMsg,
              message.type === 'error' && styles.errorMsg,
              message.type === 'warning' && styles.warningMsg,
            ]}>
              <Text style={styles.messageText}>{message.text}</Text>
            </View>
          ) : null}

          {/* Opciones adicionales */}
          <View style={styles.optionsContainer}>
            <TouchableOpacity onPress={() => router.push('/olvido-contrasena' as any)}>
              <Text style={styles.linkText}>¿Olvidaste tu contraseña?</Text>
            </TouchableOpacity>
            <View style={styles.separator} />
            <TouchableOpacity onPress={() => router.push('/desbloquear-cuenta' as any)}>
              <Text style={styles.linkText}>¿Cuenta bloqueada?</Text>
            </TouchableOpacity>
          </View>

        </View>
      </ScrollView>
    </KeyboardAvoidingView>
  );
}

const styles = StyleSheet.create({
  container: {
    flex: 1,
    backgroundColor: '#1D1A17',
  },
  scrollContainer: {
    flexGrow: 1,
    justifyContent: 'center',
    padding: 20,
  },
  loginCard: {
    backgroundColor: '#32281F',
    borderRadius: 16,
    padding: 24,
    shadowColor: '#000',
    shadowOffset: { width: 0, height: 4 },
    shadowOpacity: 0.3,
    shadowRadius: 8,
    elevation: 6,
    borderWidth: 1,
    borderColor: '#45382E',
  },
  header: {
    alignItems: 'center',
    marginBottom: 24,
  },
  logo: {
    width: '100%',
    maxWidth: 210,
    height: 89,
    marginBottom: 16,
  },
  title: {
    fontSize: 28,
    fontWeight: '700',
    color: '#F5F5F5',
    marginBottom: 8,
  },
  subtitle: {
    fontSize: 14,
    color: '#B8B1A8',
    textAlign: 'center',
  },
  formGroup: {
    marginBottom: 16,
  },
  label: {
    fontSize: 14,
    fontWeight: '600',
    color: '#F5F5F5',
    marginBottom: 8,
  },
  inputBox: {
    flexDirection: 'row',
    alignItems: 'center',
    backgroundColor: '#2D2620',
    borderRadius: 10,
    borderWidth: 1,
    borderColor: '#4A3D31',
    paddingHorizontal: 12,
    height: 48,
  },
  inputIcon: {
    marginRight: 10,
  },
  input: {
    flex: 1,
    color: '#F5F5F5',
    fontSize: 14,
  },
  eyeButton: {
    padding: 4,
  },
  loginButton: {
    backgroundColor: '#D8A85B',
    height: 48,
    borderRadius: 8,
    justifyContent: 'center',
    alignItems: 'center',
    marginTop: 8,
    marginBottom: 16,
    shadowColor: '#D8A85B',
    shadowOffset: { width: 0, height: 2 },
    shadowOpacity: 0.2,
    shadowRadius: 4,
    elevation: 3,
  },
  loginButtonText: {
    color: '#FFFFFF',
    fontSize: 16,
    fontWeight: '500',
  },
  createAccountButton: {
    minHeight: 44,
    alignItems: 'center',
    justifyContent: 'center',
    marginBottom: 8,
  },
  createAccountText: {
    color: '#D8A85B',
    fontSize: 14,
    fontWeight: '600',
  },
  menuButton: {
    minHeight: 48,
    marginTop: 12,
    borderWidth: 1,
    borderColor: '#D8A85B',
    borderRadius: 8,
    alignItems: 'center',
    justifyContent: 'center',
  },
  menuButtonText: {
    color: '#D8A85B',
    fontSize: 15,
    fontWeight: '700',
  },
  messageBox: {
    padding: 12,
    borderRadius: 8,
    marginBottom: 16,
    alignItems: 'center',
  },
  successMsg: {
    backgroundColor: 'rgba(46, 204, 113, 0.2)',
    borderColor: '#2ECC71',
    borderWidth: 1,
  },
  errorMsg: {
    backgroundColor: 'rgba(231, 76, 60, 0.2)',
    borderColor: '#E74C3C',
    borderWidth: 1,
  },
  warningMsg: {
    backgroundColor: 'rgba(216, 168, 91, 0.2)',
    borderColor: '#D8A85B',
    borderWidth: 1,
  },
  messageText: {
    color: '#F5F5F5',
    fontSize: 14,
    textAlign: 'center',
  },
  optionsContainer: {
    flexDirection: 'row',
    justifyContent: 'center',
    alignItems: 'center',
    marginTop: 8,
  },
  separator: {
    width: 1,
    height: 14,
    backgroundColor: '#45382E',
    marginHorizontal: 16,
  },
  linkText: {
    color: '#D8A85B',
    fontSize: 13,
  },
});