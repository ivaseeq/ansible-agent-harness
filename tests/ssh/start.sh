set -eu
mkdir -p /run/sshd /run/keys
cp /fixture/* /run/keys/
chown -R root:root /run/keys
chmod 600 /run/keys/host
chmod 644 /run/keys/*.pub
exec /usr/sbin/sshd -D -e -f /dev/null -h /run/keys/host \
  -o AuthorizedKeysFile=/run/keys/%u.pub -o PasswordAuthentication=no \
  -o PermitRootLogin=no -o AllowUsers="t.dzhaparov test.reader+fixture" -o DisableForwarding=yes \
  -o Subsystem="sftp internal-sftp"
