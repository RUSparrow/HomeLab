// До запуска VueTorrent: при первом заходе — тёмная тема и русский язык (дальше — как выберешь в настройках).
if (!localStorage.getItem('vuetorrent_webuiSettings')) {
  localStorage.setItem('vuetorrent_webuiSettings',
    JSON.stringify({ language: 'ru', theme: { mode: 'dark', light: 'light-redesigned', dark: 'dark-redesigned' } }));
}
