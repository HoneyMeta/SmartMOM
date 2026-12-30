import 'element-plus/dist/index.css';
import 'element-plus/theme-chalk/dark/css-vars.css';
import './design/tokens.css';
import './design/base.css';
import * as Icons from '@element-plus/icons-vue';
import ElementPlus from 'element-plus';
import elEn from 'element-plus/es/locale/lang/en';
import elZhCn from 'element-plus/es/locale/lang/zh-cn';
import elZhTw from 'element-plus/es/locale/lang/zh-tw';
import elVi from 'element-plus/es/locale/lang/vi';
import dayjs from 'dayjs';
import 'dayjs/locale/zh-cn';
import 'dayjs/locale/zh-tw';
import 'dayjs/locale/vi';
import { createApp } from 'vue';
import { i18n, lang } from './i18n';
// Translation management: administrator overrides of interface texts, merged when they arrive
fetch('/api/sysadmin/i18n/web?lang=' + encodeURIComponent(lang)).then((r) => (r.ok ? r.json() : {})).then((m) => { if (m && Object.keys(m).length) i18n.global.mergeLocaleMessage(lang, m); }).catch(() => { /* offline */ });
import App from './App.vue';
import { setAiRouter } from './ai';
import { installDesign } from './design';
import { initTheme } from './design/theme';
import { router } from './router';
import { installTour } from './tour';
import { installPerm } from './perm';
import { installTableResize } from './tableResize';

initTheme();          // light / dark mode (design/theme.ts; index.html applies the stored choice before the first paint)
// Element Plus messages + dayjs (date pickers, relative times) in the UI language
const EL_LOCALE = { en: elEn, 'zh-CN': elZhCn, 'zh-TW': elZhTw, vi: elVi }[lang];
dayjs.locale({ en: 'en', 'zh-CN': 'zh-cn', 'zh-TW': 'zh-tw', vi: 'vi' }[lang]);
const app = createApp(App);
for (const [k, c] of Object.entries(Icons)) app.component(k, c as any);
setAiRouter(router);
installTour(router);
installTableResize();          // before the first table is drawn
app.use(i18n).use(ElementPlus, { locale: EL_LOCALE }).use(installDesign).use(installPerm).use(router).mount('#app');
