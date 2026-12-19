// A file from a chat (one a teammate made, or one you sent), opened in the app's own viewer: read it here, download
// it, keep it in the Vault or share it.
import { useLocalSearchParams } from 'expo-router'
import { Linking, View } from 'react-native'
import { Download03Icon, Share08Icon, VaultIcon } from '@hugeicons/core-free-icons'

import { shareItem } from '@/components/vault/actions'
import { ViewerScreen } from '@/components/vault/viewer-screen'
import { attachmentUrl, useAttachmentUrl } from '@/lib/attachments'
import { saveAttachment, type Viewable } from '@/lib/vault'
import { useTheme } from '@/theme'
import { Text, haptic, toast } from '@/ui'

export default function ChatFile() {
  const { path, name, mime, size, pages } = useLocalSearchParams<{ path: string; name: string; mime?: string; size?: string; pages?: string }>()
  const { c } = useTheme()
  const { url: src, error } = useAttachmentUrl(path) ?? {}
  if (error) return <View style={{ flex: 1, backgroundColor: c.canvas, alignItems: 'center', justifyContent: 'center', padding: 32 }}><Text color="ink3" align="center">{error}</Text></View>
  if (!src) return <View style={{ flex: 1, backgroundColor: c.canvas }} />
  const item: Viewable = {
    id: path, name, mime: mime ?? '', size: Number(size) || 0, meta: pages ? { pages: Number(pages) } : {}, src,
    preview: `/attachments/preview?path=${encodeURIComponent(path)}&name=${encodeURIComponent(name)}`,
  }
  const download = async () => {
    haptic.tap()
    try {
      await Linking.openURL(await attachmentUrl(path, name))
    } catch (e) {
      toast({ title: 'Unable to download', body: (e as Error).message, tone: 'error' })
    }
  }
  return (
    <ViewerScreen item={item} menuLabel="More: save to Vault, share, download" menu={() => [
          { label: 'Save to Vault', icon: VaultIcon, onPress: () => saveAttachment({ path, name }).then(() => toast({ title: 'Saved to your vault', body: name, tone: 'success' }),
            (e) => toast({ title: 'Unable to save it', body: (e as Error).message, tone: 'error' })) },
          { label: 'Share', icon: Share08Icon, onPress: () => shareItem(item) },
          { label: 'Download', icon: Download03Icon, onPress: download },
    ]} />
  )
}
