# Ubuntu 24.04 с systemd — «чистый ПК» для run-test.sh. iproute2 есть в Ubuntu Server всегда,
# без него Ansible не видит LAN-адрес на первом прогоне.
FROM ubuntu:24.04
ENV container=docker DEBIAN_FRONTEND=noninteractive
RUN apt-get update && apt-get install -y systemd systemd-sysv dbus sudo locales iproute2 \
 && userdel -r ubuntu 2>/dev/null; useradd -m -s /bin/bash -G sudo sparrow \
 && echo 'sparrow:test' | chpasswd \
 && rm -f /lib/systemd/system/multi-user.target.wants/getty* \
 && apt-get clean
STOPSIGNAL SIGRTMIN+3
CMD ["/sbin/init"]
