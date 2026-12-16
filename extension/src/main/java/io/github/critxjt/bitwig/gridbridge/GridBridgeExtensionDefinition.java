package io.github.critxjt.bitwig.gridbridge;

import com.bitwig.extension.api.PlatformType;
import com.bitwig.extension.controller.AutoDetectionMidiPortNamesList;
import com.bitwig.extension.controller.ControllerExtension;
import com.bitwig.extension.controller.ControllerExtensionDefinition;
import com.bitwig.extension.controller.HardwareDeviceMatcherList;
import com.bitwig.extension.controller.api.ControllerHost;

import java.util.UUID;

/** Definition for the local Bitwig Grid bridge. */
public final class GridBridgeExtensionDefinition extends ControllerExtensionDefinition {
    @Override
    public String getName() { return Variant.NAME; }

    @Override
    public String getAuthor() { return "critx-jt"; }

    @Override
    public String getVersion() { return "0.3.0"; }

    @Override
    public UUID getId() { return Variant.ID; }

    @Override
    public int getRequiredAPIVersion() { return Variant.API_VERSION; }

    /** Bitwig 6.2 marks automation lanes and other API 26 additions as beta. */
    @Override
    public boolean isUsingBetaAPI() { return Variant.BETA_API; }

    @Override
    public String getHardwareVendor() { return "bitwig-grid-bridge"; }

    @Override
    public String getHardwareModel() { return Variant.NAME; }

    @Override
    public int getNumMidiInPorts() { return 0; }

    @Override
    public int getNumMidiOutPorts() { return 0; }

    @Override
    public void listAutoDetectionMidiPortNames(
            AutoDetectionMidiPortNamesList list, PlatformType platformType) {
        // This extension is intentionally network-only.
    }

    @Override
    public void listHardwareDevices(HardwareDeviceMatcherList matchers) {
        // No physical hardware is claimed.
    }

    @Override
    public ControllerExtension createInstance(ControllerHost host) {
        return new GridBridgeExtension(this, host);
    }
}
