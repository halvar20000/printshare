import { registerWebModule, NativeModule } from 'expo';

import type { WebDownload } from './WebDataModule';

// Web build (development previews only): the page runs in an iframe of another site - nothing to clear here.
class WebDataModule extends NativeModule<{}> {
  async clearAsync(): Promise<boolean> {
    return false;
  }
  async downloadAsync(): Promise<WebDownload> {
    throw new Error('not available in the web build');
  }
}

export default registerWebModule(WebDataModule, 'WebDataModule');
