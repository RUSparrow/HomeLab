# Защита сайтов, открытых в интернет: подключается в server после real_ip_header.
# Забаненных fail2ban (security/fail2ban, действие site-ban) не пускаем: бан — это файл с именем адреса.
access_log /var/log/nginx/access.log lab;
access_log /var/log/homelab/bad-guests.log bad_guest if=$bad_guest;
if (-f /etc/nginx/bans/site-attack/$remote_addr) { return 403; }
if (-f /etc/nginx/bans/site-scan/$remote_addr) { return 403; }
if (-f /etc/nginx/bans/ban-day/$remote_addr) { return 403; }
if (-f /etc/nginx/bans/ban-black/$remote_addr) { return 403; }
