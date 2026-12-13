"""Guards for writing outputs next to private source media.

Outputs must never replace a source recording, whether the output path names
it directly, differently (relative, .., case), or through a symlink or hard
link. Writes go to a temporary file in the destination directory and are moved
into place only when complete, so a failure leaves no partial output.
"""
import contextlib
import os
import tempfile


class OutputPathError(ValueError):
    pass


def same_file(a, b):
    """True when two paths reach the same file, existing or not."""
    a, b = os.fspath(a), os.fspath(b)
    try:
        if os.path.samefile(a, b):
            return True
    except OSError:
        pass
    return os.path.normcase(os.path.realpath(a)) == os.path.normcase(os.path.realpath(b))


def check_outputs(source, outputs, overwrite=False):
    """Validate every output path before any work starts."""
    outputs = [os.fspath(o) for o in outputs]
    for index, output in enumerate(outputs):
        if same_file(source, output):
            raise OutputPathError("Output would overwrite the source: "
                                  + os.path.basename(output))
        if any(same_file(output, other) for other in outputs[:index]):
            raise OutputPathError("Two outputs name the same file: " + os.path.basename(output))
        if os.path.isdir(output):
            raise OutputPathError("Output is a directory: " + os.path.basename(output))
        if not os.path.isdir(os.path.dirname(os.path.abspath(output))):
            raise OutputPathError("Output directory does not exist for: "
                                  + os.path.basename(output))
        if os.path.lexists(output) and not overwrite:
            raise OutputPathError("Output exists. Pass overwrite to replace it: "
                                  + os.path.basename(output))


@contextlib.contextmanager
def staged(outputs):
    """Yield temporary paths, one per output, then move them into place together.

    If the body raises, or any temporary file is missing, nothing is moved and
    the temporary files are removed. A symlink at an output path is replaced
    by the new file. It is never written through.
    """
    outputs = [os.path.abspath(os.fspath(o)) for o in outputs]
    temporaries = []
    try:
        for output in outputs:
            descriptor, path = tempfile.mkstemp(
                dir=os.path.dirname(output), prefix=".dtvox-tmp-",
                suffix=os.path.splitext(output)[1])
            os.close(descriptor)
            temporaries.append(path)
        yield list(temporaries)
        for path in temporaries:
            if not os.path.isfile(path):
                raise OutputPathError("An output was not produced.")
        for path, output in zip(temporaries, outputs):
            os.replace(path, output)
    finally:
        for path in temporaries:
            with contextlib.suppress(FileNotFoundError):
                os.unlink(path)
