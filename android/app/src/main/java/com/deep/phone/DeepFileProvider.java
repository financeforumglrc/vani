package com.deep.phone;

import android.content.ContentProvider;
import android.content.ContentValues;
import android.database.Cursor;
import android.database.MatrixCursor;
import android.net.Uri;
import android.os.ParcelFileDescriptor;
import android.provider.OpenableColumns;

import java.io.File;
import java.io.FileNotFoundException;

/**
 * 0.44.0 (APK 0.33.0): minimal read-only content provider so files auto-saved to the app's external
 * Downloads/DeepPhone folder on Android 8-9 (API 24-28, no legacy storage permission needed) can be opened in
 * other apps with a temporary read grant. Android 10+ uses MediaStore.Downloads instead and doesn't touch this.
 */
public class DeepFileProvider extends ContentProvider {
    @Override
    public boolean onCreate() {
        return true;
    }

    private File fileFor(Uri uri) throws FileNotFoundException {
        if (uri == null || getContext() == null) throw new FileNotFoundException("no uri");
        String seg = uri.getLastPathSegment();
        if (seg == null) throw new FileNotFoundException("no name");
        String name = DeepFileSync.safeName(seg);
        File dir = DeepFileSync.legacyDir(getContext());
        File f = new File(dir, name);
        try {
            String dirPath = dir.getCanonicalPath();
            String filePath = f.getCanonicalPath();
            if (!filePath.startsWith(dirPath + File.separator)) throw new FileNotFoundException("outside folder");
        } catch (Exception e) {
            throw new FileNotFoundException("bad path");
        }
        if (!f.isFile()) throw new FileNotFoundException("not found");
        return f;
    }

    @Override
    public ParcelFileDescriptor openFile(Uri uri, String mode) throws FileNotFoundException {
        if (mode != null && !mode.equals("r")) throw new FileNotFoundException("read-only");
        return ParcelFileDescriptor.open(fileFor(uri), ParcelFileDescriptor.MODE_READ_ONLY);
    }

    @Override
    public String getType(Uri uri) {
        try {
            String seg = uri == null ? "" : uri.getLastPathSegment();
            return DeepFileSync.mimeOf(seg == null ? "" : seg);
        } catch (Throwable e) {
            return "application/octet-stream";
        }
    }

    @Override
    public Cursor query(Uri uri, String[] projection, String selection, String[] selectionArgs, String sortOrder) {
        try {
            File f = fileFor(uri);
            String[] cols = projection != null ? projection
                    : new String[]{OpenableColumns.DISPLAY_NAME, OpenableColumns.SIZE};
            MatrixCursor mc = new MatrixCursor(cols, 1);
            Object[] row = new Object[cols.length];
            for (int i = 0; i < cols.length; i++) {
                if (OpenableColumns.DISPLAY_NAME.equals(cols[i])) row[i] = f.getName();
                else if (OpenableColumns.SIZE.equals(cols[i])) row[i] = f.length();
                else row[i] = null;
            }
            mc.addRow(row);
            return mc;
        } catch (Exception e) {
            return null;
        }
    }

    @Override
    public Uri insert(Uri uri, ContentValues values) {
        return null;
    }

    @Override
    public int delete(Uri uri, String selection, String[] selectionArgs) {
        return 0;
    }

    @Override
    public int update(Uri uri, ContentValues values, String selection, String[] selectionArgs) {
        return 0;
    }
}
