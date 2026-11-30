import { NativeModule, requireNativeModule } from 'expo';

export type WebDownload = {
  status: number; uri: string | null; name: string | null; contentType: string; size: number; finalUrl?: string;
};

declare class WebDataModule extends NativeModule<{}> {
  /** Delete all cookies and website data of the app's WebViews (logs out of Printables). */
  clearAsync(): Promise<boolean>;
  /** Download a file the user started on a website in the WebView, with the WebView's cookies and user agent
   *  (Android only; iOS rejects). status != 2xx → uri null. */
  downloadAsync(url: string, userAgent: string | null, referer: string | null, maxBytes: number): Promise<WebDownload>;
}

export default requireNativeModule<WebDataModule>('WebData');
