/**
 * Base URL of the QRZA API, from EXPO_PUBLIC_QRZA_API_URL (see .env.example).
 *
 * On a phone running Expo Go, localhost is the phone itself: use your computer's
 * LAN address instead, for example http://192.168.1.20:8000.
 */
export const API_URL = process.env.EXPO_PUBLIC_QRZA_API_URL ?? "http://localhost:8000";
