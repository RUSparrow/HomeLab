FROM ubuntu:24.04
ENV container=docker DEBIAN_FRONTEND=noninteractive
RUN apt-get update && apt-get install -y systemd systemd-sysv dbus sudo locales \
 && userdel -r ubuntu 2>/dev/null; useradd -m -s /bin/bash -G sudo sparrow \
 && echo 'sparrow:test' | chpasswd \
 && rm -f /lib/systemd/system/multi-user.target.wants/getty* \
 && apt-get clean
STOPSIGNAL SIGRTMIN+3
CMD ["/sbin/init"]
