import 'react-native-url-polyfill/auto'
import { Platform } from 'react-native'
import * as SecureStore from 'expo-secure-store'
import { reloadAppAsync } from 'expo'
import type { Server } from './server-discovery'

const key = 'tubelight.server.v1'
const saved = Platform.OS === 'web' ? null : SecureStore.getItem(key)
export const selected: Server | null = saved ? JSON.parse(saved) : null
export async function selectServer(server: Server | null) {
  if (server) await SecureStore.setItemAsync(key, JSON.stringify(server))
  else await SecureStore.deleteItemAsync(key)
  await reloadAppAsync()
}
