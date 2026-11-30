
#include "ns3/core-module.h"
#include "ns3/network-module.h"
#include "ns3/mobility-module.h"
#include "ns3/nr-module.h"

#include <iostream>

using namespace ns3;

int main(int argc, char* argv[])
{
    // Simulation parameters
    uint32_t numUes = 5;
    double simTime = 10.0;

    // Command-line arguments
    CommandLine cmd(__FILE__);

    cmd.AddValue("numUes", "Number of user devices", numUes);
    cmd.AddValue("simTime", "Simulation duration in seconds", simTime);

    cmd.Parse(argc, argv);

    // Reproducible random number generation
    RngSeedManager::SetSeed(1);
    RngSeedManager::SetRun(1);

    // Create the hexagonal network topology
    HexagonalGridScenarioHelper scenario;

    // Apply the default UMa scenario parameters first
    scenario.SetScenarioParameters("UMa");

    // Override the default geometry
    scenario.SetSectorization(
        HexagonalGridScenarioHelper::SINGLE);

    scenario.m_isd = 300.0;
    scenario.SetNumRings(1);
    scenario.SetUtNumber(numUes);

    scenario.AssignStreams(1);
    scenario.CreateScenario();

    // Retrieve base stations and user devices
    NodeContainer gnbNodes = scenario.GetBaseStations();
    NodeContainer ueNodes = scenario.GetUserTerminals();

    // Print scenario information
    std::cout << "\n=== 5G NR Assignment 3 ===\n";
    std::cout << "Base stations: " << gnbNodes.GetN() << "\n";
    std::cout << "User devices: " << ueNodes.GetN() << "\n";
    std::cout << "Simulation time: " << simTime << " s\n";

    // Print gNodeB positions
    std::cout << "\nBase station positions:\n";

    for (uint32_t i = 0; i < gnbNodes.GetN(); ++i)
    {
        Vector pos = gnbNodes.Get(i)
                         ->GetObject<MobilityModel>()
                         ->GetPosition();

        std::cout << "gNB " << i << ": "
                  << pos << "\n";
    }

    // Print UE positions
    std::cout << "\nUser device positions:\n";

    for (uint32_t i = 0; i < ueNodes.GetN(); ++i)
    {
        Vector pos = ueNodes.Get(i)
                         ->GetObject<MobilityModel>()
                         ->GetPosition();

        std::cout << "UE " << i << ": "
                  << pos << "\n";
    }

    // Execute the simulation
    Simulator::Stop(Seconds(simTime));
    Simulator::Run();
    Simulator::Destroy();

    std::cout << "\nSimulation completed successfully.\n";

    return 0;
}
