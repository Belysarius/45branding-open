#target illustrator

(function () {
    var directory = File($.fileName).parent;
    var master = File(directory.fsName + "/logo.svg");
    var approvedSvg = "@@APPROVED_SVG@@";
    var ai = File(directory.fsName + "/logo.ai");
    var eps = File(directory.fsName + "/logo.eps");
    var aiDraft = File(directory.fsName + "/logo-staging.ai");
    var epsDraft = File(directory.fsName + "/logo-staging.eps");
    var document = null;
    try {
        if (!master.exists || !File(directory.fsName + "/receipt.json").exists) {
            throw Error("Use the script from the approved .45branding export bundle.");
        }
        if (base64File(master) !== approvedSvg) {
            throw Error("The SVG changed after approval. Prepare a new approved bundle.");
        }
        if (ai.exists || eps.exists || aiDraft.exists || epsDraft.exists) {
            throw Error("An export file already exists. Request a fresh bundle directory.");
        }
        document = app.open(master);
        if (document.pathItems.length === 0 || document.rasterItems.length || document.placedItems.length) {
            throw Error("Illustrator did not import editable vector paths.");
        }
        var nativeOptions = new IllustratorSaveOptions();
        nativeOptions.pdfCompatible = true;
        document.saveAs(aiDraft, nativeOptions);
        document.saveAs(epsDraft, new EPSSaveOptions());
        document.close(SaveOptions.DONOTSAVECHANGES);
        document = null;
        checkVector(aiDraft);
        checkVector(epsDraft);
        if (!aiDraft.rename("logo.ai") || !epsDraft.rename("logo.eps")) {
            throw Error("Could not finalize both staged files. Use a fresh bundle for another attempt.");
        }
        alert("Saved logo.ai and logo.eps. Both reopened with editable paths. Compare both against the approved SVG before delivery.");
    } catch (error) {
        alert(".45branding: " + error.message);
    } finally {
        if (document) {
            document.close(SaveOptions.DONOTSAVECHANGES);
        }
    }

    function base64File(file) {
        file.encoding = "BINARY";
        if (!file.open("r")) {
            throw Error("Could not read the approved SVG.");
        }
        var bytes;
        try {
            bytes = file.read();
        } finally {
            file.close();
        }
        var alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
        var result = [];
        for (var i = 0; i < bytes.length; i += 3) {
            var a = bytes.charCodeAt(i) & 255;
            var b = bytes.charCodeAt(i + 1) & 255;
            var c = bytes.charCodeAt(i + 2) & 255;
            result.push(alphabet.charAt(a >> 2), alphabet.charAt(((a & 3) << 4) | (b >> 4)),
                i + 1 < bytes.length ? alphabet.charAt(((b & 15) << 2) | (c >> 6)) : "=",
                i + 2 < bytes.length ? alphabet.charAt(c & 63) : "=");
        }
        return result.join("");
    }

    function checkVector(file) {
        var reopened = app.open(file);
        try {
            if (reopened.pathItems.length === 0 || reopened.rasterItems.length || reopened.placedItems.length) {
                throw Error("Vector verification failed for " + file.name);
            }
        } finally {
            reopened.close(SaveOptions.DONOTSAVECHANGES);
        }
    }
}());
