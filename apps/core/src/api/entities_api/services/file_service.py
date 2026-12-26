# src/api/entities_api/services/file_service.py
from projectdavid_services import FileService as _FileService

from src.api.entities_api.services.storage_erasure import erasing

__all__ = [
    "FileService",
]


class FileService(_FileService):
    """The shared file service, with deletion as this deployment can do it (spec 019).

    It deletes stored objects itself, above all the bytes of an upload that then failed. Where
    a purge service holds the removal of versions, those deletions go through it too, so that
    nothing is left behind that no record names and no erasure would find. Without one, the
    backends are the shared service's own.
    """

    def _resolve_write_backend(self):
        return erasing(super()._resolve_write_backend())

    def _backend_for(self, storage_system):
        return erasing(super()._backend_for(storage_system))
