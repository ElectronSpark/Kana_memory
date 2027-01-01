"""Read-only Android microphone checks. No prompt, input stream or focus request."""
from __future__ import annotations

from enum import Enum, auto


class Microphone(Enum):
    OFF = auto()
    UNDECLARED = auto()
    ABSENT = auto()
    UNAVAILABLE = auto()
    UNKNOWN = auto()
    REQUEST = auto()
    GRANTED = auto()

    @property
    def usable(self):
        return self in (Microphone.REQUEST, Microphone.GRANTED)


_PERMISSION = "android.permission.RECORD_AUDIO"


def preflight(app, *, enabled=False, owner=None):
    """Read the installed app's own declaration and current input state.

    REQUEST means a user-initiated request is permissible, not that Android
    will show a dialog. GRANTED does not guarantee a successful capture.
    """
    if enabled is not True:
        return Microphone.OFF
    try:
        if app.platform.name != "android":
            return Microphone.UNKNOWN
        java = app.platform._jclass
        activity = java("org.beeware.android.MainActivity").singletonThis
        if activity is None or (owner is not None and activity != owner):
            return Microphone.UNKNOWN
        manager = activity.getPackageManager()
        package = activity.getPackageName()
        pm = java("android.content.pm.PackageManager")
        info = manager.getPackageInfo(package, pm.GET_PERMISSIONS)
        permissions = info.requestedPermissions
        if permissions is None or not any(p == _PERMISSION for p in permissions):
            return Microphone.UNDECLARED
        feature = manager.hasSystemFeature(pm.FEATURE_MICROPHONE)
        if feature is not True:
            return Microphone.ABSENT if feature is False else Microphone.UNKNOWN
        audio = activity.getSystemService("audio")
        muted = audio.isMicrophoneMute()
        if muted is not False:
            return Microphone.UNAVAILABLE if muted is True else Microphone.UNKNOWN
        inputs = audio.getDevices(java("android.media.AudioManager").GET_DEVICES_INPUTS)
        if inputs is None:
            return Microphone.UNKNOWN
        if not len(inputs):
            return Microphone.UNAVAILABLE
        if not any(device.isSource() is True for device in inputs):
            return Microphone.UNKNOWN
        value = activity.checkSelfPermission(_PERMISSION)
        if type(value) is not int:
            return Microphone.UNKNOWN
        if value == pm.PERMISSION_GRANTED:
            return Microphone.GRANTED
        if value == pm.PERMISSION_DENIED:
            blocked = manager.isPermissionRevokedByPolicy(_PERMISSION, package)
            if blocked is False:
                return Microphone.REQUEST
            if blocked is True:
                return Microphone.UNAVAILABLE
    except Exception:
        # Do not persist device details, package information or exception text.
        pass
    return Microphone.UNKNOWN
