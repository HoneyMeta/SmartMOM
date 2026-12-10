import 'element-plus/dist/index.css';
import 'element-plus/theme-chalk/dark/css-vars.css';
import './design/tokens.css';
import './design/base.css';
import * as Icons from '@element-plus/icons-vue';
import ElementPlus from 'element-plus';
import elEn from 'element-plus/es/locale/lang/en';
import elZhCn from 'element-plus/es/locale/lang/zh-cn';
import { createApp } from 'vue';
import { i18n, isZh } from './i18n';
import App from './App.vue';
import { setAiRouter } from './ai';
import { installDesign } from './design';
import { initTheme } from './design/theme';
import { router } from './router';
import { installTour } from './tour';
import { installPerm } from './perm';

initTheme();          // light / dark mode (design/theme.ts; index.html applies the stored choice before the first paint)
const app = createApp(App);
for (const [k, c] of Object.entries(Icons)) app.component(k, c as any);
setAiRouter(router);
installTour(router);
app.use(i18n).use(ElementPlus, { locale: isZh ? elZhCn : elEn }).use(installDesign).use(installPerm).use(router).mount('#app');
